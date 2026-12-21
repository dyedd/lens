from graphlib import CycleError, TopologicalSorter

from lens_gateway.core.errors import InvalidInputError, ResourceConflictError
from lens_gateway.core.model_group_status import (
    build_model_group_channel_lookups,
    evaluate_model_group_item,
)
from lens_gateway.models.channels import ChannelConfig
from lens_gateway.models.model_groups import (
    ModelGroupItemInput,
    ModelGroupItemState,
    ModelRouteEntry,
    RouteEntry,
)
from pydantic import TypeAdapter
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from lens_backend.persistence.entities import ModelGroupEntity, ModelGroupItemEntity
from lens_backend.persistence.group_rule_codec import parse_fallback_group_ids

entries_codec = TypeAdapter(list[RouteEntry])


def entries_of(group: ModelGroupEntity) -> list[RouteEntry]:
    return (
        entries_codec.validate_json(group.route_entries_json)
        if group.route_entries_json
        else []
    )


def encode_entries(entries: list[RouteEntry] | None) -> str | None:
    return entries_codec.dump_json(entries).decode() if entries else None


def route_item(entry: ModelRouteEntry) -> ModelGroupItemInput:
    return ModelGroupItemInput(
        channel_id=entry.channel_id,
        credential_id=entry.credential_id,
        model_name=entry.model_name,
        enabled=entry.enabled,
    )


async def lock_groups(session: AsyncSession) -> None:
    if session.get_bind().dialect.name == "postgresql":
        await session.execute(
            text("LOCK TABLE model_groups IN SHARE ROW EXCLUSIVE MODE")
        )
    else:
        await session.execute(text("UPDATE model_groups SET id=id WHERE 0"))


async def validate_graph(
    session: AsyncSession,
    changed: ModelGroupEntity | None = None,
    channels: list[ChannelConfig] | None = None,
) -> None:
    await session.flush()
    groups = {
        group.id: group for group in await session.scalars(select(ModelGroupEntity))
    }
    graph = TopologicalSorter[str]()
    mixed = await session.scalar(
        select(ModelGroupItemEntity.id)
        .join(ModelGroupEntity, ModelGroupItemEntity.group_id == ModelGroupEntity.id)
        .where(ModelGroupEntity.route_entries_json.is_not(None))
        .limit(1)
    )
    if mixed is not None:
        raise InvalidInputError("Composite routes cannot have direct members")
    for group in groups.values():
        entries = entries_of(group)
        if group.route_group_id and (entries or group.pricing_group_id):
            raise InvalidInputError("Aliases cannot have routes or a pricing source")
        if entries and group.match_regex:
            raise InvalidInputError(
                "Composite routes cannot have direct members or matching rules"
            )
        if group.pricing_group_id:
            source = groups.get(group.pricing_group_id)
            if (
                not source
                or source.id == group.id
                or source.pricing_group_id
                or source.route_group_id
                or source.route_entries_json
            ):
                raise InvalidInputError(f"Invalid pricing source for {group.name}")
        edges = parse_fallback_group_ids(group.fallback_group_ids_json)
        if any(
            target in groups and groups[target].route_entries_json for target in edges
        ):
            raise InvalidInputError("Fallback targets must be direct groups")
        if group.route_group_id:
            edges.append(group.route_group_id)
        if any(
            target not in groups or groups[target].route_group_id for target in edges
        ):
            raise InvalidInputError(
                f"Invalid alias or fallback target for {group.name}"
            )
        seen: set[str | tuple[str, str, str]] = set()
        for entry in entries:
            if entry.kind == "group":
                key = entry.group_id
                if key not in groups:
                    raise InvalidInputError(f"Unknown route group: {key}")
                if groups[key].route_group_id or groups[key].route_entries_json:
                    raise InvalidInputError(
                        f"Only direct execution groups can be members of {group.name}"
                    )
                edges.append(key)
            else:
                key = (entry.channel_id, entry.credential_id, entry.model_name)
            if key in seen:
                raise InvalidInputError(f"Duplicate route entry in {group.name}")
            seen.add(key)
        graph.add(group.id, *edges)
    try:
        graph.prepare()
    except CycleError as error:
        raise InvalidInputError(
            "Route cycle: " + " -> ".join(groups[key].name for key in error.args[1])
        ) from error
    if changed and changed.route_entries_json and channels is not None:
        lookups = build_model_group_channel_lookups(channels)
        for entry in entries_of(changed):
            if (
                entry.kind == "model"
                and evaluate_model_group_item(route_item(entry), lookups).state
                == ModelGroupItemState.INVALID
            ):
                raise InvalidInputError(f"Unknown model route: {entry.model_name}")


async def check_dependents(
    session: AsyncSession, group_id: str, *, merging: bool
) -> None:
    dependents: list[str] = []
    alias = False
    fallback = False
    for group in await session.scalars(select(ModelGroupEntity)):
        by_alias = not merging and group.route_group_id == group_id
        by_fallback = not merging and group_id in parse_fallback_group_ids(
            group.fallback_group_ids_json
        )
        if (
            by_alias
            or by_fallback
            or group.pricing_group_id == group_id
            or any(
                entry.kind == "group" and entry.group_id == group_id
                for entry in entries_of(group)
            )
        ):
            dependents.append(group.name)
            alias |= by_alias
            fallback |= by_fallback
    if dependents:
        names = ", ".join(sorted(dependents))
        if alias:
            raise InvalidInputError(
                f"Model group is still referenced by route groups: {names}"
            )
        reason = "as a fallback" if fallback else "by model groups"
        raise ResourceConflictError(
            f"Model group is still referenced {reason}: {names}"
        )
