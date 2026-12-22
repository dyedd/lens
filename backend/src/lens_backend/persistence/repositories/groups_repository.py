from __future__ import annotations

import uuid

from lens_gateway.core.errors import (
    InvalidInputError,
    ResourceConflictError,
    ResourceNotFoundError,
)
from lens_gateway.core.model_group_matching import (
    combine_model_group_patterns,
    compile_model_group_pattern,
)
from lens_gateway.core.model_group_status import ChannelSnapshot
from lens_gateway.models.channels import ChannelConfig
from lens_gateway.models.model_groups import (
    ModelGroupItemInput,
    ModelGroupMemberSource,
)
from sqlalchemy import (
    delete,
    select,
    update,
)
from sqlalchemy.dialects.postgresql import insert as postgresql_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from lens_backend.core.model_prices import canonical_model_price_key
from lens_backend.models.model_groups import (
    ModelGroupCandidatesRequest,
    ModelGroupCandidatesResponse,
    ModelGroupCreate,
    ModelGroupItemView,
    ModelGroupPlacementResponse,
    ModelGroupReconcileReport,
    ModelGroupUpdate,
    ModelGroupView,
    UnplacedModelRemovalResponse,
    UnplacedModelView,
)
from lens_backend.persistence.channel_store import (
    ChannelStore,
    bump_channel_config_revision,
)
from lens_backend.persistence.entities import (
    ModelGroupAutoCreateExclusionEntity,
    ModelGroupEntity,
    ModelGroupItemEntity,
    SiteDiscoveredModelEntity,
)
from lens_backend.persistence.group_graph import (
    check_dependents,
    encode_entries,
    entries_of,
    lock_groups,
    validate_graph,
)
from lens_backend.persistence.group_rule_codec import (
    dump_fallback_group_ids,
    dump_rule_ids,
    dump_rules,
    parse_fallback_group_ids,
)
from lens_backend.persistence.repositories.group_placement import (
    build_group_coverage,
    build_unplaced_models,
)
from lens_backend.persistence.repositories.group_read import (
    build_group_candidates,
    hydrate_groups,
    list_ready_channel_items,
    load_group_items,
)
from lens_backend.persistence.repositories.group_reconcile import (
    reconcile_group_members,
)
from lens_backend.persistence.repositories.group_write import (
    exclude_removed_auto_members,
    replace_group_items,
    validate_group_payload,
)
from lens_backend.persistence.repositories.model_price_repository import PriceQuote


def _view_to_input(item: ModelGroupItemView) -> ModelGroupItemInput:
    return ModelGroupItemInput(
        channel_id=item.channel_id,
        credential_id=item.credential_id,
        model_name=item.model_name,
        enabled=item.enabled,
        source=item.source,
    )


class ModelGroupRepository:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        channel_store: ChannelStore,
    ) -> None:
        self._session_factory = session_factory
        self._channel_store = channel_store

    async def list_groups(
        self, *, channels: list[ChannelConfig] | None = None
    ) -> list[ModelGroupView]:
        effective_channels = (
            channels
            if channels is not None
            else await self._channel_store.list_channels()
        )
        async with self._session_factory() as session:
            entities = (
                (
                    await session.execute(
                        select(ModelGroupEntity).order_by(ModelGroupEntity.name)
                    )
                )
                .scalars()
                .all()
            )
            return await hydrate_groups(session, entities, effective_channels)

    async def get_group(
        self, group_id: str, *, channels: list[ChannelConfig] | None = None
    ) -> ModelGroupView:
        effective_channels = (
            channels
            if channels is not None
            else await self._channel_store.list_channels()
        )
        async with self._session_factory() as session:
            entity = await session.get(ModelGroupEntity, group_id)
            if entity is None:
                raise ResourceNotFoundError(group_id)
            hydrated = await hydrate_groups(session, [entity], effective_channels)
            return hydrated[0]

    async def resolve_groups_for_routing(
        self,
        *,
        group_id: str | None,
        name: str,
        channels: ChannelSnapshot,
        quotes: dict[str, PriceQuote],
    ) -> list[ModelGroupView]:
        """Load the requested group and its execution group in one session."""
        async with self._session_factory() as session:
            if group_id is not None:
                entity = await session.get(ModelGroupEntity, group_id)
                if entity is None:
                    raise ResourceNotFoundError(group_id)
            else:
                entity = await session.scalar(
                    select(ModelGroupEntity).where(
                        ModelGroupEntity.name == name.strip()
                    )
                )
                if entity is None:
                    return []
            return await hydrate_groups(
                session, [entity], channels, include_route_groups=True, quotes=quotes
            )

    async def list_group_candidates(
        self, payload: ModelGroupCandidatesRequest
    ) -> ModelGroupCandidatesResponse:
        """Return enabled model candidates and evaluate selected members."""
        channels = await self._channel_store.list_channels()
        return build_group_candidates(payload, channels)

    async def create_group(self, payload: ModelGroupCreate) -> ModelGroupView:
        channels = await self._channel_store.list_channels()
        async with self._session_factory() as session:
            await lock_groups(session)
            route_group = await validate_group_payload(
                session,
                payload.name,
                route_group_id=payload.route_group_id,
                items=payload.items,
                fallback_group_ids=payload.fallback_group_ids,
                channels=channels,
                excluded_items=payload.excluded_items,
            )
            entity = ModelGroupEntity(
                id=str(uuid.uuid4()),
                name=payload.name.strip(),
                route_entries_json=encode_entries(payload.route_entries),
                pricing_group_id=payload.pricing_group_id or None,
                price_key=canonical_model_price_key(payload.name),
                strategy=payload.strategy.value,
                route_group_id=route_group.id if route_group is not None else "",
                match_regex=payload.match_regex,
                match_regex_operator=payload.match_regex_operator,
                match_rule_ids_json=dump_rule_ids([]),
                param_override=dump_rules(payload.param_override),
                headers_json=dump_rules(payload.headers),
                fallback_group_ids_json=dump_fallback_group_ids(
                    payload.fallback_group_ids
                ),
                context_window=payload.context_window,
            )
            session.add(entity)
            await session.flush()
            replace_group_items(
                session, entity.id, payload.items, payload.excluded_items
            )
            await validate_graph(session, entity, channels)
            await session.commit()
            await session.refresh(entity)
            hydrated = await hydrate_groups(session, [entity], channels)
            return hydrated[0]

    async def update_group(
        self, group_id: str, payload: ModelGroupUpdate
    ) -> ModelGroupView:
        channels = await self._channel_store.list_channels()
        async with self._session_factory() as session:
            await lock_groups(session)
            entity = await session.get(ModelGroupEntity, group_id)
            if entity is None:
                raise ResourceNotFoundError(group_id)

            next_name = (
                payload.name.strip() if payload.name is not None else entity.name
            )
            is_renamed = next_name != entity.name
            next_route_group_id = (
                payload.route_group_id
                if payload.route_group_id is not None
                else entity.route_group_id
            )
            inbound_route_group_result = await session.execute(
                select(ModelGroupEntity.id)
                .where(ModelGroupEntity.route_group_id == group_id)
                .where(ModelGroupEntity.id != group_id)
                .limit(1)
            )
            has_inbound_route_group = (
                inbound_route_group_result.scalar_one_or_none() is not None
            )
            if next_route_group_id and has_inbound_route_group:
                raise InvalidInputError(
                    "Execution groups referenced by route groups cannot become route groups"
                )
            replaces_items = (
                payload.items is not None or payload.excluded_items is not None
            )
            current_item_views = []
            current_excluded_views = []
            if replaces_items:
                current_items = await load_group_items(
                    session,
                    [group_id],
                    channels,
                )
                current_item_views = current_items.members.get(group_id, [])
                current_excluded_views = current_items.excluded.get(group_id, [])
            next_items = (
                payload.items
                if payload.items is not None
                else [_view_to_input(item) for item in current_item_views]
            )
            next_excluded_items = (
                payload.excluded_items
                if payload.excluded_items is not None
                else [_view_to_input(item) for item in current_excluded_views]
            )
            next_fallback_group_ids = (
                payload.fallback_group_ids
                if payload.fallback_group_ids is not None
                else parse_fallback_group_ids(entity.fallback_group_ids_json)
            )
            route_group = await validate_group_payload(
                session,
                next_name,
                route_group_id=next_route_group_id,
                items=next_items if replaces_items else None,
                exclude_group_id=group_id,
                fallback_group_ids=next_fallback_group_ids,
                channels=channels,
                existing_items=current_item_views,
                excluded_items=next_excluded_items,
            )
            if not entity.price_key:
                entity.price_key = canonical_model_price_key(entity.name)
            changes = payload.model_dump(exclude_unset=True)
            if "route_entries" in changes:
                changes.pop("route_entries")
                entity.route_entries_json = encode_entries(payload.route_entries)
            if "pricing_group_id" in changes:
                entity.pricing_group_id = changes.pop("pricing_group_id") or None
            for key, value in changes.items():
                if key == "strategy" and value is not None:
                    entity.strategy = value.value
                elif key == "match_regex":
                    if value is not None:
                        entity.match_regex = value
                        entity.match_rule_ids_json = dump_rule_ids([])
                elif key == "match_regex_operator":
                    if value is not None:
                        entity.match_regex_operator = value
                elif key in {"items", "excluded_items"}:
                    continue
                elif key == "fallback_group_ids":
                    entity.fallback_group_ids_json = dump_fallback_group_ids(value)
                elif key == "headers":
                    entity.headers_json = dump_rules(value)
                elif key == "param_override":
                    entity.param_override = dump_rules(value)
                elif key == "route_group_id":
                    entity.route_group_id = (
                        route_group.id if route_group is not None else ""
                    )
                elif key == "name" and value is not None:
                    entity.name = value.strip()
                else:
                    setattr(entity, key, value)

            if entity.route_group_id:
                entity.match_regex = ""
                entity.match_regex_operator = "or"
                entity.match_rule_ids_json = dump_rule_ids([])

            if replaces_items:
                excludes_removed_automatic_members = (
                    not entity.route_group_id
                    and not entity.route_entries_json
                    and payload.excluded_items is None
                )
                if excludes_removed_automatic_members:
                    next_excluded_items = [
                        *next_excluded_items,
                        *exclude_removed_auto_members(
                            entity,
                            current_item_views,
                            next_items,
                            next_excluded_items,
                        ),
                    ]
                await session.execute(
                    delete(ModelGroupItemEntity).where(
                        ModelGroupItemEntity.group_id == group_id
                    )
                )
                replace_group_items(
                    session,
                    group_id,
                    next_items,
                    next_excluded_items,
                )
            elif is_renamed:
                await session.execute(
                    update(ModelGroupItemEntity)
                    .where(ModelGroupItemEntity.group_id == group_id)
                    .values(source=ModelGroupMemberSource.MANUAL.value)
                )

            await validate_graph(session, entity, channels)
            await session.commit()
            await session.refresh(entity)
            hydrated = await hydrate_groups(session, [entity], channels)
            return hydrated[0]

    async def delete_group(self, group_id: str) -> None:
        """Delete an unreferenced model group and its members."""
        async with self._session_factory() as session:
            await lock_groups(session)
            entity = await session.get(ModelGroupEntity, group_id)
            if entity is None:
                raise ResourceNotFoundError(group_id)
            await check_dependents(session, group_id, merging=False)
            if not entity.route_group_id:
                model_names = set(
                    await session.scalars(
                        select(ModelGroupItemEntity.model_name).where(
                            ModelGroupItemEntity.group_id == group_id
                        )
                    )
                )
                model_names.add(entity.name)
                insert = (
                    sqlite_insert
                    if session.get_bind().dialect.name == "sqlite"
                    else postgresql_insert
                )
                await session.execute(
                    insert(ModelGroupAutoCreateExclusionEntity).on_conflict_do_nothing(
                        index_elements=[ModelGroupAutoCreateExclusionEntity.model_name]
                    ),
                    [{"model_name": name} for name in sorted(model_names)],
                )
            await session.execute(
                delete(ModelGroupItemEntity).where(
                    ModelGroupItemEntity.group_id == group_id
                )
            )
            await session.delete(entity)
            await session.commit()

    async def merge_group(self, group_id: str, target_group_id: str) -> ModelGroupView:
        """Fold a group's members and references into another execution group."""
        channels = await self._channel_store.list_channels()
        async with self._session_factory() as session:
            await lock_groups(session)
            source = await session.get(ModelGroupEntity, group_id)
            if source is None:
                raise ResourceNotFoundError(group_id)
            target = await session.get(ModelGroupEntity, target_group_id)
            if target is None:
                raise ResourceNotFoundError(target_group_id)
            if source.id == target.id:
                raise ResourceConflictError("Model group cannot merge into itself")
            await check_dependents(session, source.id, merging=True)
            if source.route_entries_json or target.route_entries_json:
                raise ResourceConflictError("Composite groups cannot be merged")
            if target.route_group_id.strip():
                raise ResourceConflictError("Merge target must be an execution group")

            item_rows = (
                (
                    await session.execute(
                        select(ModelGroupItemEntity)
                        .where(
                            ModelGroupItemEntity.group_id.in_([target.id, source.id])
                        )
                        .order_by(
                            ModelGroupItemEntity.sort_order.asc(),
                            ModelGroupItemEntity.id.asc(),
                        )
                    )
                )
                .scalars()
                .all()
            )
            target_rows = [row for row in item_rows if row.group_id == target.id]
            member_keys = {
                (row.channel_id, row.credential_id, row.model_name)
                for row in target_rows
            }
            next_sort_order = len(target_rows)
            for row in item_rows:
                if row.group_id != source.id:
                    continue
                row_key = (row.channel_id, row.credential_id, row.model_name)
                if row_key in member_keys:
                    await session.delete(row)
                    continue
                member_keys.add(row_key)
                row.group_id = target.id
                row.sort_order = next_sort_order
                next_sort_order += 1

            for entity in (await session.execute(select(ModelGroupEntity))).scalars():
                if entity.id == source.id:
                    continue
                if entity.route_group_id == source.id:
                    entity.route_group_id = target.id
                fallback_group_ids = parse_fallback_group_ids(
                    entity.fallback_group_ids_json
                )
                if source.id in fallback_group_ids:
                    entity.fallback_group_ids_json = dump_fallback_group_ids(
                        [
                            fallback_id
                            for fallback_id in dict.fromkeys(
                                target.id if item == source.id else item
                                for item in fallback_group_ids
                            )
                            if fallback_id != entity.id
                        ]
                    )

            if target.context_window is None:
                target.context_window = source.context_window
            target_pattern = target.match_regex.strip()
            source_pattern = source.match_regex.strip()
            if target_pattern and source_pattern:
                try:
                    target.match_regex = combine_model_group_patterns(
                        [target_pattern, source_pattern]
                    )
                except ValueError as exc:
                    raise InvalidInputError(str(exc)) from exc
                target.match_regex_operator = "or"
                target.match_rule_ids_json = dump_rule_ids([])
            elif source_pattern:
                target.match_regex = source_pattern
                target.match_regex_operator = (
                    source.match_regex_operator
                    if source.match_regex_operator in {"and", "or"}
                    else "or"
                )
                target.match_rule_ids_json = dump_rule_ids([])
            elif not target_pattern:
                target.match_regex = ""
                target.match_regex_operator = "or"
                target.match_rule_ids_json = dump_rule_ids([])
            await session.delete(source)
            await validate_graph(session)
            await session.commit()
            hydrated = await hydrate_groups(session, [target], channels)
            return hydrated[0]

    async def list_price_keys(self) -> list[str]:
        async with self._session_factory() as session:
            groups = await session.scalars(
                select(ModelGroupEntity).order_by(ModelGroupEntity.name)
            )
            keys: set[str] = set()
            for group in groups:
                keys.add(group.price_key or group.name)
                for entry in entries_of(group):
                    if entry.billing_model_name:
                        keys.add(entry.billing_model_name)
                    elif entry.kind == "model" and not group.pricing_group_id:
                        keys.add(entry.model_name)
            return sorted(keys)

    async def reconcile_group_members(
        self,
        *,
        placement_names: set[str] | None = None,
        into_group_id: str | None = None,
    ) -> ModelGroupReconcileReport:
        channels = await self._channel_store.list_channels()
        async with self._session_factory() as session:
            report = await reconcile_group_members(
                session,
                channels,
                placement_names=placement_names,
                into_group_id=into_group_id,
            )
            await session.commit()
            return report

    async def list_unplaced_models(self) -> list[UnplacedModelView]:
        channels = await self._channel_store.list_channels()
        groups = await self.list_groups(channels=channels)
        return build_unplaced_models(
            [
                build_group_coverage(
                    group,
                    (
                        (direct_pattern,)
                        if (
                            direct_pattern := compile_model_group_pattern(
                                group.match_regex
                            )
                        )
                        else ()
                    ),
                    group.match_regex_operator
                    if group.match_regex_operator in {"and", "or"}
                    else "or",
                )
                for group in groups
            ],
            list_ready_channel_items(channels),
        )

    async def place_models(
        self, model_names: list[str] | None = None, group_id: str = ""
    ) -> ModelGroupPlacementResponse:
        if group_id:
            return await self._place_models_into_group(model_names or [], group_id)
        if model_names is None:
            model_names = [
                item.model_name for item in await self.list_unplaced_models()
            ]
        report = await self.reconcile_group_members(placement_names=set(model_names))
        created_ids = {group.id for group in report.created_groups}
        groups = await self.list_groups()
        return ModelGroupPlacementResponse(
            created=[group for group in groups if group.id in created_ids],
            joined=[
                change
                for change in report.added
                if change.source == ModelGroupMemberSource.PLACEMENT
                and change.group_id not in created_ids
            ],
            unplaced=report.pending,
        )

    async def _place_models_into_group(
        self, model_names: list[str], group_id: str
    ) -> ModelGroupPlacementResponse:
        names = [name.strip() for name in model_names if name.strip()]
        if not names:
            raise InvalidInputError("At least one model name is required")
        async with self._session_factory() as session:
            entity = await session.get(ModelGroupEntity, group_id)
            if entity is None:
                raise ResourceNotFoundError(group_id)
            if entity.route_group_id.strip() or entity.route_entries_json:
                raise InvalidInputError("Route groups cannot receive members directly")
        report = await self.reconcile_group_members(
            placement_names=set(names), into_group_id=group_id
        )
        return ModelGroupPlacementResponse(
            created=[],
            joined=[change for change in report.added if change.group_id == group_id],
            unplaced=report.pending,
        )

    async def remove_unplaced_models(
        self, model_names: list[str]
    ) -> UnplacedModelRemovalResponse:
        names = set(model_names)
        unplaced_names = {view.model_name for view in await self.list_unplaced_models()}
        if covered := sorted(names - unplaced_names):
            raise InvalidInputError(
                "Models are still placed in model groups or not offered: "
                + ", ".join(covered)
            )
        async with self._session_factory() as session:
            rows = (
                await session.execute(
                    select(SiteDiscoveredModelEntity)
                    .where(SiteDiscoveredModelEntity.model_name.in_(names))
                    .where(SiteDiscoveredModelEntity.enabled == 1)
                )
            ).scalars()
            deleted = 0
            for entity in rows:
                await session.delete(entity)
                deleted += 1
            if deleted:
                await bump_channel_config_revision(session)
            await session.commit()
        return UnplacedModelRemovalResponse(deleted=deleted)
