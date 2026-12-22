"""Reconcile groups by name and rules; manual members stay until their target is gone."""

from __future__ import annotations

import re
import uuid
from collections import defaultdict
from dataclasses import dataclass, field

from lens_gateway.core.model_group_matching import (
    MatchRegexOperator,
    compile_model_group_pattern,
    matches_model_group,
    matching_groups_by_model,
)
from lens_gateway.core.model_group_status import (
    ModelGroupChannelLookup,
    build_model_group_channel_lookups,
    evaluate_model_group_item,
)
from lens_gateway.models.channels import ChannelConfig
from lens_gateway.models.model_groups import (
    ModelGroupItemInput,
    ModelGroupItemState,
    ModelGroupMemberSource,
)
from lens_gateway.models.protocols import RoutingStrategy
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from lens_backend.models.model_groups import (
    ModelGroupItemView,
    ModelGroupMemberChangeView,
    ModelGroupReconcileReport,
    ModelGroupRefView,
)
from lens_backend.persistence.entities import (
    ModelGroupAutoCreateExclusionEntity,
    ModelGroupEntity,
    ModelGroupItemEntity,
)
from lens_backend.persistence.repositories.group_placement import (
    GroupCoverage,
    build_unplaced_models,
    is_placeable_as_new_group,
)
from lens_backend.persistence.repositories.group_read import list_ready_channel_items

_AUTO_SOURCES = frozenset(
    {ModelGroupMemberSource.RULE, ModelGroupMemberSource.PLACEMENT}
)

type MemberKey = tuple[str, str, str]
type CredentialModelKey = tuple[str, str]


def _matches_group(state: _GroupMemberState, model_name: str) -> bool:
    return matches_model_group(
        state.entity.name, model_name, state.patterns, state.match_regex_operator
    )


def _row_key(row: ModelGroupItemEntity) -> MemberKey:
    return row.channel_id, row.credential_id, row.model_name


def _is_dead_target(
    row: ModelGroupItemEntity, lookups: dict[str, ModelGroupChannelLookup]
) -> bool:
    return (
        evaluate_model_group_item(
            ModelGroupItemInput(
                channel_id=row.channel_id,
                credential_id=row.credential_id,
                model_name=row.model_name,
            ),
            lookups,
        ).state
        == ModelGroupItemState.INVALID
    )


@dataclass(slots=True)
class _GroupMemberState:
    entity: ModelGroupEntity
    patterns: tuple[re.Pattern[str], ...]
    members: list[ModelGroupItemEntity]
    excluded: list[ModelGroupItemEntity]
    match_regex_operator: MatchRegexOperator = "or"
    is_reordered: bool = False

    def keys(self) -> set[MemberKey]:
        return {_row_key(row) for row in (*self.members, *self.excluded)}

    def exclusion_keys(self) -> set[CredentialModelKey]:
        return {(row.credential_id, row.model_name) for row in self.excluded}

    def covered_model_names(self) -> frozenset[str]:
        return frozenset(row.model_name for row in (*self.members, *self.excluded))


@dataclass(slots=True)
class _ReconcileRun:
    session: AsyncSession
    lookups: dict[str, ModelGroupChannelLookup]
    ready_items: list[ModelGroupItemView]
    groups: dict[str, _GroupMemberState]
    report: ModelGroupReconcileReport = field(default_factory=ModelGroupReconcileReport)
    deleted_rows: list[ModelGroupItemEntity] = field(default_factory=list)

    def describe(
        self,
        state: _GroupMemberState,
        row: ModelGroupItemEntity,
    ) -> ModelGroupMemberChangeView:
        lookup = self.lookups.get(row.channel_id)
        credential = lookup.credentials_by_id.get(row.credential_id) if lookup else None
        return ModelGroupMemberChangeView(
            group_id=state.entity.id,
            group_name=state.entity.name,
            channel_id=row.channel_id,
            channel_name=lookup.channel.name if lookup else "",
            credential_id=row.credential_id,
            credential_name=credential.remark if credential else "",
            model_name=row.model_name,
            source=ModelGroupMemberSource(row.source),
        )

    def delete(self, state: _GroupMemberState, row: ModelGroupItemEntity) -> None:
        state.members.remove(row)
        self.deleted_rows.append(row)
        state.is_reordered = True

    def add(
        self,
        state: _GroupMemberState,
        items: list[ModelGroupItemView],
        source: ModelGroupMemberSource,
    ) -> None:
        existing_keys = state.keys()
        exclusion_keys = state.exclusion_keys()
        enabled_by_member: dict[CredentialModelKey, bool] = {}
        for row in state.members:
            member_key = (row.credential_id, row.model_name)
            enabled_by_member[member_key] = enabled_by_member.get(
                member_key, False
            ) or bool(row.enabled)
        for item in items:
            key = (item.channel_id, item.credential_id, item.model_name)
            member_key = (item.credential_id, item.model_name)
            if key in existing_keys or member_key in exclusion_keys:
                continue
            deleted = next(
                (
                    row
                    for row in self.deleted_rows
                    if row.group_id == state.entity.id and _row_key(row) == key
                ),
                None,
            )
            if deleted is not None:
                self.deleted_rows.remove(deleted)
                deleted.source = source.value
                deleted.excluded = 0
                self.report.removed[:] = [
                    change
                    for change in self.report.removed
                    if (
                        change.group_id,
                        change.channel_id,
                        change.credential_id,
                        change.model_name,
                    )
                    != (state.entity.id, *key)
                ]
                state.members.append(deleted)
                existing_keys.add(key)
                state.is_reordered = True
                continue
            existing_keys.add(key)
            row = ModelGroupItemEntity(
                group_id=state.entity.id,
                channel_id=item.channel_id,
                credential_id=item.credential_id,
                model_name=item.model_name,
                enabled=int(enabled_by_member.get(member_key, True)),
                source=source.value,
                excluded=0,
                sort_order=0,
            )
            self.session.add(row)
            state.members.append(row)
            state.is_reordered = True
            self.report.added.append(self.describe(state, row))


async def reconcile_group_members(
    session: AsyncSession,
    channels: list[ChannelConfig],
    *,
    placement_names: set[str] | None = None,
    into_group_id: str | None = None,
) -> ModelGroupReconcileReport:
    """Save name-matched members and place uncovered models.

    ``placement_names`` limits which unplaced models may join or create a
    group; every other stage still runs. ``into_group_id`` sends those
    names into one existing execution group instead of same-named ones.
    """
    run = await _start_reconcile_run(session, channels)
    _join_matching_members(run)
    await _place_uncovered_models(run, placement_names, into_group_id)
    for row in run.deleted_rows:
        await session.delete(row)
    for state in run.groups.values():
        if state.is_reordered:
            for index, row in enumerate(state.members):
                row.sort_order = index
    return run.report


async def _start_reconcile_run(
    session: AsyncSession, channels: list[ChannelConfig]
) -> _ReconcileRun:
    entities = list(
        (
            await session.execute(
                select(ModelGroupEntity)
                .where(
                    ModelGroupEntity.route_group_id == "",
                    ModelGroupEntity.route_entries_json.is_(None),
                )
                .order_by(ModelGroupEntity.name)
            )
        )
        .scalars()
        .all()
    )
    rows = (
        (
            await session.execute(
                select(ModelGroupItemEntity)
                .where(
                    ModelGroupItemEntity.group_id.in_(
                        [entity.id for entity in entities]
                    )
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
    groups = {
        entity.id: _GroupMemberState(
            entity=entity,
            patterns=(
                (direct_pattern,)
                if (direct_pattern := compile_model_group_pattern(entity.match_regex))
                else ()
            ),
            match_regex_operator=(
                entity.match_regex_operator
                if entity.match_regex_operator in {"and", "or"}
                else "or"
            ),
            members=[],
            excluded=[],
        )
        for entity in entities
    }
    for row in rows:
        state = groups[row.group_id]
        (state.excluded if row.excluded else state.members).append(row)
    return _ReconcileRun(
        session=session,
        lookups=build_model_group_channel_lookups(channels),
        ready_items=list_ready_channel_items(channels),
        groups=groups,
    )


def _join_matching_members(run: _ReconcileRun) -> None:
    matches = matching_groups_by_model(
        (
            (
                state.entity.id,
                state.entity.name,
                state.patterns,
                state.match_regex_operator,
            )
            for state in run.groups.values()
        ),
        (item.model_name for item in run.ready_items),
    )
    items_by_group: dict[str, list[ModelGroupItemView]] = defaultdict(list)
    for item in run.ready_items:
        for group_id in matches[item.model_name]:
            items_by_group[group_id].append(item)
    for state in run.groups.values():
        for row in list(state.members):
            if _is_dead_target(row, run.lookups) or (
                ModelGroupMemberSource(row.source) in _AUTO_SOURCES
                and not _matches_group(state, row.model_name)
            ):
                run.report.removed.append(run.describe(state, row))
                run.delete(state, row)
        for row in list(state.excluded):
            if _is_dead_target(row, run.lookups):
                state.excluded.remove(row)
                run.deleted_rows.append(row)
        if items := items_by_group.get(state.entity.id):
            run.add(state, items, ModelGroupMemberSource.PLACEMENT)


async def _place_uncovered_models(
    run: _ReconcileRun,
    placement_names: set[str] | None,
    into_group_id: str | None = None,
) -> None:
    route_groups = (
        (
            await run.session.execute(
                select(ModelGroupEntity).where(
                    (ModelGroupEntity.route_group_id != "")
                    | ModelGroupEntity.route_entries_json.is_not(None)
                )
            )
        )
        .scalars()
        .all()
    )
    coverage = [
        GroupCoverage(
            id=state.entity.id,
            name=state.entity.name,
            is_route_group=False,
            patterns=state.patterns,
            match_regex_operator=state.match_regex_operator,
            covered_model_names=state.covered_model_names(),
        )
        for state in run.groups.values()
    ] + [
        GroupCoverage(
            id=entity.id,
            name=entity.name,
            is_route_group=True,
            patterns=(),
            match_regex_operator="or",
            covered_model_names=frozenset(),
        )
        for entity in route_groups
    ]
    groups_by_name = {
        state.entity.name.casefold(): state for state in run.groups.values()
    }
    target = run.groups.get(into_group_id) if into_group_id else None
    auto_create_exclusions = {
        name.casefold()
        for name in await run.session.scalars(
            select(ModelGroupAutoCreateExclusionEntity.model_name)
        )
    }
    ready_items_by_name: dict[str, list[ModelGroupItemView]] = defaultdict(list)
    for item in run.ready_items:
        ready_items_by_name[item.model_name.casefold()].append(item)
    for view in build_unplaced_models(coverage, run.ready_items):
        is_requested = placement_names is None or view.model_name in placement_names
        if not is_requested:
            run.report.pending.append(view)
            continue
        view_name_key = view.model_name.casefold()
        items = ready_items_by_name[view_name_key]
        if target is not None:
            run.add(target, items, ModelGroupMemberSource.MANUAL)
            continue
        same_named = groups_by_name.get(view_name_key)
        if same_named is not None and any(
            _matches_group(same_named, item.model_name) for item in items
        ):
            run.add(same_named, items, ModelGroupMemberSource.PLACEMENT)
            continue
        if not is_placeable_as_new_group(view) or (
            placement_names is None and view_name_key in auto_create_exclusions
        ):
            run.report.pending.append(view)
            continue
        entity = ModelGroupEntity(
            id=str(uuid.uuid4()),
            name=view.model_name,
            strategy=RoutingStrategy.FAILOVER.value,
            route_group_id="",
            fallback_group_ids_json="[]",
        )
        run.session.add(entity)
        state = _GroupMemberState(
            entity=entity,
            patterns=(),
            match_regex_operator="or",
            members=[],
            excluded=[],
        )
        run.groups[entity.id] = state
        groups_by_name[entity.name.casefold()] = state
        run.report.created_groups.append(
            ModelGroupRefView(id=entity.id, name=entity.name)
        )
        run.add(state, items, ModelGroupMemberSource.PLACEMENT)
