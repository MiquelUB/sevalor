"""a036: Fitxa 360 Proveïdors (camps complets, revisió OCR, devolucions, notes i import d'albarans).

Revision ID: a036_proveidors_fitxa360
Revises: a035_resync_prefactura_ot
Create Date: 2026-12-17
"""

from typing import Sequence, Union

from alembic import op

revision: str = "a036_proveidors_fitxa360"
down_revision: Union[str, Sequence[str], None] = "a035_resync_prefactura_ot"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    statements = [
        """
        ALTER TABLE public.proveidors
            ADD COLUMN IF NOT EXISTS nom_comercial VARCHAR(200),
            ADD COLUMN IF NOT EXISTS telefon_secundari VARCHAR(30),
            ADD COLUMN IF NOT EXISTS adreca_fiscal TEXT,
            ADD COLUMN IF NOT EXISTS codi_postal VARCHAR(15),
            ADD COLUMN IF NOT EXISTS poblacio VARCHAR(100),
            ADD COLUMN IF NOT EXISTS provincia VARCHAR(100),
            ADD COLUMN IF NOT EXISTS web VARCHAR(255),
            ADD COLUMN IF NOT EXISTS persona_contacte VARCHAR(150),
            ADD COLUMN IF NOT EXISTS dades_contacte TEXT,
            ADD COLUMN IF NOT EXISTS condicions_pagament VARCHAR(100),
            ADD COLUMN IF NOT EXISTS dies_pagament INTEGER DEFAULT 30,
            ADD COLUMN IF NOT EXISTS descompte_general_percent NUMERIC(5, 2) NOT NULL DEFAULT 0.00,
            ADD COLUMN IF NOT EXISTS percentatge_retencio_garantia NUMERIC(5, 2) NOT NULL DEFAULT 0.00,
            ADD COLUMN IF NOT EXISTS notes TEXT,
            ADD COLUMN IF NOT EXISTS pendent_revisio BOOLEAN NOT NULL DEFAULT false,
            ADD COLUMN IF NOT EXISTS origen_alta VARCHAR(30) NOT NULL DEFAULT 'MANUAL',
            ADD COLUMN IF NOT EXISTS revisat_at TIMESTAMPTZ,
            ADD COLUMN IF NOT EXISTS revisat_per_nom VARCHAR(150)
        """,
        """
        ALTER TABLE public.albarans_proveidor
            ADD COLUMN IF NOT EXISTS import_total NUMERIC(12, 2) NOT NULL DEFAULT 0.00,
            ADD COLUMN IF NOT EXISTS notes TEXT
        """,
        """
        UPDATE public.proveidors
        SET pendent_revisio = true,
            origen_alta = 'OCR_MAGATZEM'
        WHERE pendent_revisio = false
          AND revisat_at IS NULL
          AND (
              UPPER(COALESCE(TRIM(nif), '')) IN ('', 'B00000000', '000000000')
              OR LOWER(COALESCE(rao_social, '')) LIKE '%revisar%'
              OR LOWER(COALESCE(rao_social, '')) LIKE '%proveïdor general%'
          )
        """,
        """
        CREATE TABLE IF NOT EXISTS public.devolucions_proveidor (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            empresa_id UUID NOT NULL REFERENCES public.empreses(id) ON DELETE CASCADE,
            proveidor_id UUID NOT NULL REFERENCES public.proveidors(id) ON DELETE CASCADE,
            albara_id UUID REFERENCES public.albarans_proveidor(id) ON DELETE SET NULL,
            article_id UUID REFERENCES public.articles(id) ON DELETE SET NULL,
            numero_devolucio VARCHAR(60) NOT NULL,
            data_devolucio DATE NOT NULL DEFAULT CURRENT_DATE,
            descripcio VARCHAR(300) NOT NULL,
            quantitat NUMERIC(12, 3) NOT NULL DEFAULT 1.000,
            import_eur NUMERIC(12, 2) NOT NULL DEFAULT 0.00,
            motiu VARCHAR(50) NOT NULL DEFAULT 'DEFECTUOS',
            estat VARCHAR(30) NOT NULL DEFAULT 'PENDENT_ABONAMENT',
            numero_abonament VARCHAR(100),
            descomptat_estoc BOOLEAN NOT NULL DEFAULT false,
            notes TEXT,
            usuari_nom VARCHAR(150),
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS public.notes_proveidor (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            empresa_id UUID NOT NULL REFERENCES public.empreses(id) ON DELETE CASCADE,
            proveidor_id UUID NOT NULL REFERENCES public.proveidors(id) ON DELETE CASCADE,
            tipus VARCHAR(30) NOT NULL DEFAULT 'GENERAL',
            contingut TEXT NOT NULL,
            autor_nom VARCHAR(150),
            autor_rol VARCHAR(40),
            created_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """,
        "CREATE INDEX IF NOT EXISTS idx_proveidors_empresa_revisio ON public.proveidors(empresa_id, pendent_revisio)",
        "CREATE INDEX IF NOT EXISTS idx_devolucions_prov_emp_prov ON public.devolucions_proveidor(empresa_id, proveidor_id, data_devolucio DESC)",
        "CREATE INDEX IF NOT EXISTS idx_notes_prov_emp_prov ON public.notes_proveidor(empresa_id, proveidor_id, created_at DESC)",
        "CREATE INDEX IF NOT EXISTS idx_albarans_prov_emp_prov ON public.albarans_proveidor(empresa_id, proveidor_id, data_albara DESC)",
        "CREATE INDEX IF NOT EXISTS idx_factures_prov_emp_prov ON public.factures_proveidor(empresa_id, proveidor_id, data_factura DESC)",
    ]

    for table_name in ("devolucions_proveidor", "notes_proveidor"):
        statements.extend(
            [
                f"ALTER TABLE public.{table_name} ENABLE ROW LEVEL SECURITY",
                f"ALTER TABLE public.{table_name} FORCE ROW LEVEL SECURITY",
                f"DROP POLICY IF EXISTS rls_tenant_isolation ON public.{table_name}",
                f"""
                CREATE POLICY rls_tenant_isolation ON public.{table_name}
                    USING (empresa_id = NULLIF(current_setting('app.current_empresa_id', true), '')::uuid)
                    WITH CHECK (empresa_id = NULLIF(current_setting('app.current_empresa_id', true), '')::uuid)
                """,
                f"""
                DO $$
                BEGIN
                    IF EXISTS (SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = 'sevalor_app') THEN
                        GRANT SELECT, INSERT, UPDATE, DELETE ON public.{table_name} TO sevalor_app;
                    END IF;
                END $$
                """,
            ]
        )

    for stmt in statements:
        op.execute(stmt)


def downgrade() -> None:
    statements = [
        "DROP TABLE IF EXISTS public.notes_proveidor CASCADE",
        "DROP TABLE IF EXISTS public.devolucions_proveidor CASCADE",
        """
        ALTER TABLE public.albarans_proveidor
            DROP COLUMN IF EXISTS notes,
            DROP COLUMN IF EXISTS import_total
        """,
        """
        ALTER TABLE public.proveidors
            DROP COLUMN IF EXISTS revisat_per_nom,
            DROP COLUMN IF EXISTS revisat_at,
            DROP COLUMN IF EXISTS origen_alta,
            DROP COLUMN IF EXISTS pendent_revisio,
            DROP COLUMN IF EXISTS notes,
            DROP COLUMN IF EXISTS percentatge_retencio_garantia,
            DROP COLUMN IF EXISTS descompte_general_percent,
            DROP COLUMN IF EXISTS dies_pagament,
            DROP COLUMN IF EXISTS condicions_pagament,
            DROP COLUMN IF EXISTS dades_contacte,
            DROP COLUMN IF EXISTS persona_contacte,
            DROP COLUMN IF EXISTS web,
            DROP COLUMN IF EXISTS provincia,
            DROP COLUMN IF EXISTS poblacio,
            DROP COLUMN IF EXISTS codi_postal,
            DROP COLUMN IF EXISTS adreca_fiscal,
            DROP COLUMN IF EXISTS telefon_secundari,
            DROP COLUMN IF EXISTS nom_comercial
        """,
    ]
    for stmt in statements:
        op.execute(stmt)
