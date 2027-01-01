"""Reading and writing the table of the translations module, inside the transaction given."""

from collections.abc import Sequence

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import distinct_on, insert

from quranp_backend.platform.database import Tx
from quranp_backend.platform.texts import MadeTexts
from quranp_backend.translations.tables import TranslationRow


async def add(tx: Tx, result: str, made: MadeTexts) -> None:
    """Save a translation. If there is one already, it stays."""
    await tx.session.execute(
        insert(TranslationRow)
        .values(
            result=result,
            source=made.source.id,
            version=made.version,
            language=made.source.language,
            edition=made.source.edition,
            translator=made.source.translator,
            credit=made.source.credit,
            texts=list(made.texts),
            created_at=tx.now,
        )
        .on_conflict_do_nothing()
    )


async def find(
    tx: Tx, result: str, sources: Sequence[str], *, oldest: int = 0
) -> list[TranslationRow]:
    """Return the translations of a result there are, the newest version of each source."""
    found = await tx.session.scalars(
        select(TranslationRow)
        .where(
            TranslationRow.result == result,
            TranslationRow.source.in_(sources),
            TranslationRow.version >= oldest,
        )
        .ext(distinct_on(TranslationRow.source))
        .order_by(TranslationRow.source, TranslationRow.version.desc())
    )
    return list(found)
