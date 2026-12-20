from __future__ import annotations

from dataclasses import dataclass

from lens_gateway.core.errors import InvalidInputError, ResourceNotFoundError
from lens_gateway.core.model_prices import (
    PRICE_PAYLOAD_FIELDS,
    canonical_model_price_key,
)
from lens_gateway.core.protocol_reachability import infer_client_protocols
from lens_gateway.core.runtime_channel_ids import split_runtime_channel_id
from lens_gateway.models.model_prices import (
    ModelPriceItem,
    ModelPriceListResponse,
    ModelPriceUpdate,
)
from lens_gateway.models.protocols import ProtocolKind
from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from lens_backend.persistence.entities import (
    ModelGroupEntity,
    ModelGroupItemEntity,
    ModelPriceEntity,
    SettingEntity,
)
from lens_backend.persistence.group_graph import entries_of
from lens_backend.persistence.settings_keys import SETTING_MODEL_PRICE_LAST_SYNC_AT


@dataclass(frozen=True, slots=True)
class ModelCostEstimate:
    input_cost_usd: float = 0.0
    output_cost_usd: float = 0.0
    total_cost_usd: float = 0.0
    billing_mode: str = "tokens"
    billing_units: int = 0


def _model_price_entity(
    item: dict[str, int | float | str],
) -> ModelPriceEntity | None:
    key = canonical_model_price_key(str(item.get("model_key") or ""))
    if not key:
        return None
    return ModelPriceEntity(
        model_key=key,
        display_name=str(item.get("display_name") or key),
        input_price_per_million=float(item.get("input_price_per_million") or 0.0),
        image_input_price_per_million=float(
            item.get(
                "image_input_price_per_million", item.get("input_price_per_million")
            )
            or 0.0
        ),
        output_price_per_million=float(item.get("output_price_per_million") or 0.0),
        cache_read_price_per_million=float(
            item.get("cache_read_price_per_million") or 0.0
        ),
        cache_write_price_per_million=float(
            item.get("cache_write_price_per_million") or 0.0
        ),
        image_price_per_image=float(item.get("image_price_per_image") or 0.0),
        pricing_mode=str(item.get("pricing_mode") or "tokens"),
        manual_override=bool(item.get("manual_override", False)),
    )


async def _replace_model_prices(
    session_factory: async_sessionmaker[AsyncSession],
    model_prices: list[dict[str, int | float | str]],
) -> None:
    async with session_factory() as session:
        await session.execute(
            delete(ModelPriceEntity).where(ModelPriceEntity.manual_override == 0)
        )
        for item in model_prices:
            entity = _model_price_entity(item)
            if entity is not None:
                session.add(entity)
        await session.commit()


async def _sync_model_prices(
    session_factory: async_sessionmaker[AsyncSession],
    model_prices: list[dict[str, int | float | str]],
    *,
    synced_at: str,
    allowed_keys: list[str],
    restore_key: str | None = None,
) -> None:
    async with session_factory() as session:
        existing_rows = (
            (await session.execute(select(ModelPriceEntity))).scalars().all()
        )
        entities_by_key = {item.model_key: item for item in existing_rows}

        if restore_key is not None and restore_key not in entities_by_key:
            raise ResourceNotFoundError(restore_key)
        for item in model_prices:
            key = canonical_model_price_key(str(item.get("model_key") or ""))
            if not key:
                continue
            entity = entities_by_key.get(key)
            if entity is None:
                session.add(_model_price_entity(item))
                continue
            statement = update(ModelPriceEntity).where(
                ModelPriceEntity.model_key == key
            )
            if restore_key is None:
                statement = statement.where(ModelPriceEntity.manual_override == 0)
            await session.execute(
                statement.values(
                    **{field: item.get(field) for field in PRICE_PAYLOAD_FIELDS},
                    display_name=str(
                        item.get("display_name") or entity.display_name or key
                    ),
                    pricing_mode=str(item.get("pricing_mode") or "tokens"),
                    manual_override=0,
                )
            )

        if restore_key is not None:
            await _set_model_price_sync_time(session, synced_at)
            await session.commit()
            return

        canonical_allowed_keys = {
            canonical_model_price_key(item)
            for item in allowed_keys
            if canonical_model_price_key(item)
        }
        if canonical_allowed_keys:
            await session.execute(
                delete(ModelPriceEntity).where(
                    ModelPriceEntity.model_key.not_in(canonical_allowed_keys),
                    ModelPriceEntity.manual_override == 0,
                )
            )
        else:
            await session.execute(
                delete(ModelPriceEntity).where(ModelPriceEntity.manual_override == 0)
            )

        await _set_model_price_sync_time(session, synced_at)
        await session.commit()


async def _set_model_price_sync_time(session: AsyncSession, value: str) -> None:
    entity = await session.get(SettingEntity, SETTING_MODEL_PRICE_LAST_SYNC_AT)
    if entity is None:
        session.add(SettingEntity(key=SETTING_MODEL_PRICE_LAST_SYNC_AT, value=value))
    else:
        entity.value = value


@dataclass(frozen=True, slots=True)
class PriceQuote:
    pricing_mode: str
    input_price_per_million: float
    image_input_price_per_million: float
    output_price_per_million: float
    cache_read_price_per_million: float
    cache_write_price_per_million: float
    image_price_per_image: float


@dataclass(frozen=True, slots=True)
class BillingSource:
    group_id: str | None
    group_name: str | None
    key: str
    quote: PriceQuote | None


async def _price_targets(session: AsyncSession) -> dict[str, set[ProtocolKind]]:
    groups = list(
        await session.scalars(
            select(ModelGroupEntity).where(ModelGroupEntity.route_group_id == "")
        )
    )
    channels = await session.execute(
        select(ModelGroupItemEntity.group_id, ModelGroupItemEntity.channel_id).where(
            ModelGroupItemEntity.excluded == 0
        )
    )
    by_group: dict[str, set[ProtocolKind]] = {}
    for group_id, channel_id in channels:
        parsed = split_runtime_channel_id(channel_id)
        if parsed:
            by_group.setdefault(group_id, set()).update(
                infer_client_protocols([parsed[1]])
            )
    own_keys = {
        group.id: canonical_model_price_key(group.price_key or group.name)
        for group in groups
        if not group.route_entries_json and not group.pricing_group_id
    }
    targets: dict[str, set[ProtocolKind]] = {}
    for group in groups:
        if not group.route_entries_json:
            key = own_keys[group.pricing_group_id or group.id]
            targets.setdefault(key, set()).update(by_group.get(group.id, ()))
            continue
        source_key = (
            own_keys[group.pricing_group_id] if group.pricing_group_id else None
        )
        for entry in entries_of(group):
            name = entry.billing_model_name or source_key
            if entry.kind == "group":
                if name:
                    targets.setdefault(canonical_model_price_key(name), set()).update(
                        by_group.get(entry.group_id, ())
                    )
                continue
            key = canonical_model_price_key(name or entry.model_name)
            protocols = targets.setdefault(key, set())
            if parsed := split_runtime_channel_id(entry.channel_id):
                protocols.update(infer_client_protocols([parsed[1]]))
    return targets


class ModelPriceRepository:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def estimate_model_cost(
        self,
        entity: PriceQuote | None,
        input_tokens: int,
        output_tokens: int,
        cache_read_input_tokens: int = 0,
        cache_write_input_tokens: int = 0,
        image_count: int = 0,
        rate_multiplier: float | None = None,
        image_input_tokens: int = 0,
    ) -> ModelCostEstimate:
        if entity is None:
            return ModelCostEstimate()

        if entity.pricing_mode == "free":
            return ModelCostEstimate(billing_mode="free")

        multiplier = 1.0 if rate_multiplier is None else float(rate_multiplier)

        if entity.pricing_mode == "non_tokens":
            billing_units = max(image_count, 0)
            output_cost = (
                billing_units * float(entity.image_price_per_image or 0.0) * multiplier
            )
            rounded_cost = round(output_cost, 8)
            return ModelCostEstimate(
                output_cost_usd=rounded_cost,
                total_cost_usd=rounded_cost,
                billing_mode="non_tokens",
                billing_units=billing_units,
            )

        total_input_tokens = max(input_tokens, 0)
        cache_read_tokens = max(cache_read_input_tokens, 0)
        cache_write_tokens = max(cache_write_input_tokens, 0)
        image_tokens = min(
            max(image_input_tokens, 0),
            max(total_input_tokens - cache_read_tokens - cache_write_tokens, 0),
        )
        regular_input_tokens = max(
            total_input_tokens - cache_read_tokens - cache_write_tokens - image_tokens,
            0,
        )

        input_cost = (regular_input_tokens / 1_000_000) * float(
            entity.input_price_per_million
        )
        input_cost += (image_tokens / 1_000_000) * float(
            entity.image_input_price_per_million
        )
        input_cost += (cache_read_tokens / 1_000_000) * float(
            entity.cache_read_price_per_million
        )
        input_cost += (cache_write_tokens / 1_000_000) * float(
            entity.cache_write_price_per_million
        )
        output_cost = (max(output_tokens, 0) / 1_000_000) * float(
            entity.output_price_per_million
        )
        input_cost *= multiplier
        output_cost *= multiplier
        total_cost = input_cost + output_cost
        return ModelCostEstimate(
            input_cost_usd=round(input_cost, 8),
            output_cost_usd=round(output_cost, 8),
            total_cost_usd=round(total_cost, 8),
            billing_mode="tokens",
        )

    async def list_model_prices(self) -> ModelPriceListResponse:
        async with self._session_factory() as session:
            price_rows = (
                (
                    await session.execute(
                        select(ModelPriceEntity).order_by(
                            ModelPriceEntity.display_name.asc(),
                            ModelPriceEntity.model_key.asc(),
                        )
                    )
                )
                .scalars()
                .all()
            )
            protocols_by_key = await _price_targets(session)
            last_synced_at = await session.get(
                SettingEntity, SETTING_MODEL_PRICE_LAST_SYNC_AT
            )

        prices_by_key = {item.model_key: item for item in price_rows}
        items: list[ModelPriceItem] = []
        for key in sorted(protocols_by_key):
            price_entity = prices_by_key.get(key)
            items.append(
                ModelPriceItem(
                    model_key=key,
                    display_name=price_entity.display_name if price_entity else key,
                    protocols=sorted(
                        protocols_by_key.get(key, set()), key=lambda value: value.value
                    ),
                    input_price_per_million=(
                        float(price_entity.input_price_per_million)
                        if price_entity is not None
                        else 0.0
                    ),
                    output_price_per_million=(
                        float(price_entity.output_price_per_million)
                        if price_entity is not None
                        else 0.0
                    ),
                    cache_read_price_per_million=(
                        float(price_entity.cache_read_price_per_million)
                        if price_entity is not None
                        else 0.0
                    ),
                    cache_write_price_per_million=(
                        float(price_entity.cache_write_price_per_million)
                        if price_entity is not None
                        else 0.0
                    ),
                    image_price_per_image=(
                        float(price_entity.image_price_per_image)
                        if price_entity is not None
                        else 0.0
                    ),
                    pricing_mode=(
                        price_entity.pricing_mode
                        if price_entity is not None
                        else "free"
                    ),
                    image_input_price_per_million=(
                        float(price_entity.image_input_price_per_million)
                        if price_entity is not None
                        else 0.0
                    ),
                    manual_override=bool(price_entity.manual_override)
                    if price_entity is not None
                    else False,
                )
            )

        return ModelPriceListResponse(
            items=items,
            last_synced_at=(
                last_synced_at.value
                if last_synced_at is not None and last_synced_at.value.strip()
                else None
            ),
        )

    async def upsert_model_price(
        self, model_key: str, payload: ModelPriceUpdate
    ) -> ModelPriceItem:
        model_key = canonical_model_price_key(model_key)
        if not model_key:
            raise InvalidInputError("Model key is required")

        async with self._session_factory() as session:
            targets = await _price_targets(session)
            if model_key not in targets:
                raise InvalidInputError(
                    "Model price requires an existing execution group or composite route"
                )

            entity = await session.get(ModelPriceEntity, model_key)
            pricing_mode = payload.pricing_mode or (
                "non_tokens" if payload.image_price_per_image > 0 else "tokens"
            )
            input_price = float(payload.input_price_per_million)
            image_input_price = (
                float(payload.image_input_price_per_million)
                if payload.image_input_price_per_million is not None
                else input_price
            )
            output_price = float(payload.output_price_per_million)
            cache_read_price = float(payload.cache_read_price_per_million)
            cache_write_price = float(payload.cache_write_price_per_million)
            unit_price = float(payload.image_price_per_image)
            if pricing_mode == "free":
                input_price = image_input_price = output_price = 0.0
                cache_read_price = cache_write_price = unit_price = 0.0
            elif pricing_mode == "non_tokens":
                input_price = output_price = cache_read_price = cache_write_price = 0.0
                image_input_price = 0.0
            else:
                unit_price = 0.0
            if not any(
                (
                    input_price,
                    image_input_price,
                    output_price,
                    cache_read_price,
                    cache_write_price,
                    unit_price,
                )
            ):
                pricing_mode = "free"
            display_name = payload.display_name.strip() or model_key
            if entity is None:
                entity = ModelPriceEntity(
                    model_key=model_key,
                    display_name=display_name,
                    input_price_per_million=input_price,
                    image_input_price_per_million=image_input_price,
                    output_price_per_million=output_price,
                    cache_read_price_per_million=cache_read_price,
                    cache_write_price_per_million=cache_write_price,
                    image_price_per_image=unit_price,
                    pricing_mode=pricing_mode,
                    manual_override=True,
                )
                session.add(entity)
            else:
                entity.display_name = display_name
                entity.input_price_per_million = input_price
                entity.image_input_price_per_million = image_input_price
                entity.output_price_per_million = output_price
                entity.cache_read_price_per_million = cache_read_price
                entity.cache_write_price_per_million = cache_write_price
                entity.image_price_per_image = unit_price
                entity.pricing_mode = pricing_mode
                entity.manual_override = 1

            await session.commit()

        protocols = sorted(targets[model_key], key=lambda value: value.value)
        return ModelPriceItem(
            model_key=model_key,
            display_name=display_name,
            protocols=protocols,
            input_price_per_million=input_price,
            image_input_price_per_million=image_input_price,
            output_price_per_million=output_price,
            cache_read_price_per_million=cache_read_price,
            cache_write_price_per_million=cache_write_price,
            image_price_per_image=unit_price,
            pricing_mode=pricing_mode,
            manual_override=True,
        )

    async def replace_model_prices(
        self, model_prices: list[dict[str, int | float | str]]
    ) -> None:
        await _replace_model_prices(self._session_factory, model_prices)

    async def sync_model_prices(
        self,
        model_prices: list[dict[str, int | float | str]],
        *,
        synced_at: str,
        allowed_keys: list[str],
        restore_key: str | None = None,
    ) -> None:
        """Synchronize model prices and the source timestamp atomically."""
        await _sync_model_prices(
            self._session_factory,
            model_prices,
            synced_at=synced_at,
            allowed_keys=allowed_keys,
            restore_key=restore_key,
        )
