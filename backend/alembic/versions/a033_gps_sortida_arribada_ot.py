"""a033: Afegeix precisió GPS a usuaris i posició de sortida de trajecte (gps_sortida_lat/lng, hora_sortida_trajecte) a ordres_treball.

Revision ID: a033_gps_sortida_arribada_ot
Revises: a032_usuari_posicio_gps
Create Date: 2026-12-02
"""

from typing import Sequence, Union

from alembic import op

revision: str = "a033_gps_sortida_arribada_ot"
down_revision: Union[str, Sequence[str], None] = "a032_usuari_posicio_gps"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE public.usuaris
            ADD COLUMN IF NOT EXISTS ultima_posicio_precisio_m NUMERIC(8, 2);
        """
    )
    op.execute(
        """
        ALTER TABLE public.ordres_treball
            ADD COLUMN IF NOT EXISTS gps_sortida_lat NUMERIC(9, 6),
            ADD COLUMN IF NOT EXISTS gps_sortida_lng NUMERIC(9, 6),
            ADD COLUMN IF NOT EXISTS hora_sortida_trajecte TIMESTAMPTZ;
        """
    )


def downgrade() -> None:
    op.execute(
        """
        ALTER TABLE public.ordres_treball
            DROP COLUMN IF EXISTS hora_sortida_trajecte,
            DROP COLUMN IF EXISTS gps_sortida_lng,
            DROP COLUMN IF EXISTS gps_sortida_lat;
        """
    )
    op.execute(
        """
        ALTER TABLE public.usuaris
            DROP COLUMN IF EXISTS ultima_posicio_precisio_m;
        """
    )
