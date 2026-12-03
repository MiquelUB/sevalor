"""a035: Funció SQL SECURITY DEFINER per sincronitzar pre-factures en esborrany (ESBORRANY_PREFACTURA) des de les seves OTs.

Preserva intactes les polítiques RLS `economics_boss_only_*` sobre factures emeses a Veri*factu.
També millora el càlcul de `cost_unitari_historic` utilitzant PMP (`pmp_actual` / `preu_cost_mitja` / `preu_cost`).

Revision ID: a035_resync_prefactura_ot
Revises: a034_prefactura_ot_complet
Create Date: 2026-12-03
"""

from typing import Sequence, Union

from alembic import op

revision: str = "a035_resync_prefactura_ot"
down_revision: Union[str, Sequence[str], None] = "a034_prefactura_ot_complet"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        """
        CREATE OR REPLACE FUNCTION public.sincronitzar_prefactura_ot_autoritzada(
            p_empresa_id UUID,
            p_usuari_id UUID,
            p_factura_id UUID,
            p_linies JSONB,
            p_data_operacio DATE DEFAULT NULL,
            p_referencia_client TEXT DEFAULT NULL
        )
        RETURNS JSONB
        LANGUAGE plpgsql
        SECURITY DEFINER
        SET search_path = public
        AS $$
        DECLARE
            v_ctx_emp TEXT := NULLIF(current_setting('app.current_empresa_id', true), '');
            v_ctx_rol TEXT := UPPER(COALESCE(NULLIF(current_setting('app.current_user_role', true), ''), ''));
            v_fac RECORD;
            v_lin JSONB;
            v_qty NUMERIC(12, 3);
            v_pvp NUMERIC(10, 2);
            v_iva_pct NUMERIC(4, 2);
            v_sub NUMERIC(12, 2);
            v_compte_pgc TEXT;
            v_obra_id UUID;
            v_art_id UUID;
            v_cost_hist NUMERIC(12, 4);
            v_base_total NUMERIC(12, 2) := 0;
            v_iva_total NUMERIC(12, 2) := 0;
            v_suplerts_total NUMERIC(12, 2) := 0;
            v_ret_irpf_pct NUMERIC(8, 4) := 0;
            v_ret_gar_pct NUMERIC(8, 4) := 0;
            v_import_ret_irpf NUMERIC(12, 2) := 0;
            v_import_ret_gar NUMERIC(12, 2) := 0;
            v_total_verifactu NUMERIC(12, 2) := 0;
            v_liquid_total NUMERIC(12, 2) := 0;
            v_num_serie TEXT;
            v_lin_id UUID;
            v_linies_out JSONB := '[]'::jsonb;
            v_sello TEXT;
        BEGIN
            IF v_ctx_emp IS NULL OR v_ctx_emp::uuid <> p_empresa_id THEN
                RAISE EXCEPTION 'TENANT_CONTEXT_MISMATCH' USING ERRCODE = '42501';
            END IF;
            IF v_ctx_rol NOT IN ('BOSS', 'SUPERADMIN', 'SECRETARIA', 'COMPTABILITAT', 'ENGINYER') THEN
                RAISE EXCEPTION 'ROLE_NOT_AUTHORIZED' USING ERRCODE = '42501';
            END IF;

            SELECT
                id,
                exercici,
                serie,
                numero_factura,
                num_serie_verifactu,
                estat_document,
                es_inversio_subjecte_passiu,
                base_imposable,
                import_retencio,
                import_retencio_garantia_4308,
                data_operacio,
                referencia_client
            INTO v_fac
            FROM public.factures_capcalera
            WHERE id = p_factura_id
              AND empresa_id = p_empresa_id
            FOR UPDATE;

            IF NOT FOUND THEN
                RAISE EXCEPTION 'PREFACTURA_NOT_FOUND' USING ERRCODE = 'P0002';
            END IF;
            IF UPPER(COALESCE(v_fac.estat_document, '')) <> 'ESBORRANY_PREFACTURA' THEN
                RAISE EXCEPTION 'PREFACTURA_NOT_DRAFT' USING ERRCODE = 'P0001';
            END IF;
            IF p_linies IS NULL OR jsonb_typeof(p_linies) <> 'array' OR jsonb_array_length(p_linies) = 0 THEN
                RAISE EXCEPTION 'PREFACTURA_EMPTY_LINES' USING ERRCODE = 'P0001';
            END IF;

            -- Preservar percentatges de retenció IRPF i Garantia 4308 si existien a l'esborrany
            IF COALESCE(v_fac.base_imposable, 0) > 0 THEN
                IF COALESCE(v_fac.import_retencio, 0) > 0 THEN
                    v_ret_irpf_pct := (v_fac.import_retencio / v_fac.base_imposable) * 100.0;
                END IF;
                IF COALESCE(v_fac.import_retencio_garantia_4308, 0) > 0 THEN
                    v_ret_gar_pct := (v_fac.import_retencio_garantia_4308 / v_fac.base_imposable) * 100.0;
                END IF;
            END IF;

            -- Recalcular base, suplerts (554) i quota d'IVA agrupant per tipus d'IVA (Spec 007 RF-07)
            SELECT
                COALESCE(SUM(CASE WHEN NOT es_suplert THEN base_tipus ELSE 0 END), 0)::NUMERIC(12, 2),
                COALESCE(SUM(CASE WHEN es_suplert THEN base_tipus ELSE 0 END), 0)::NUMERIC(12, 2),
                COALESCE(
                    SUM(
                        CASE
                            WHEN es_suplert OR COALESCE(v_fac.es_inversio_subjecte_passiu, FALSE) THEN 0
                            ELSE ROUND(base_tipus * (iva_pct / 100.0), 2)
                        END
                    ),
                    0
                )::NUMERIC(12, 2)
            INTO v_base_total, v_suplerts_total, v_iva_total
            FROM (
                SELECT
                    LEFT(COALESCE(NULLIF(TRIM(elem->>'compte_pgc'), ''), '700000'), 3) = '554' AS es_suplert,
                    ROUND(COALESCE((elem->>'tipus_iva')::NUMERIC, 21), 2) AS iva_pct,
                    SUM(
                        ROUND(
                            ROUND(COALESCE((elem->>'quantitat')::NUMERIC, 1), 3)
                            * ROUND(COALESCE((elem->>'preu_venda_unitari')::NUMERIC, 0), 2),
                            2
                        )
                    ) AS base_tipus
                FROM jsonb_array_elements(p_linies) AS elem
                GROUP BY
                    LEFT(COALESCE(NULLIF(TRIM(elem->>'compte_pgc'), ''), '700000'), 3) = '554',
                    ROUND(COALESCE((elem->>'tipus_iva')::NUMERIC, 21), 2)
            ) AS totals_per_iva;

            v_total_verifactu := ROUND(v_base_total + v_iva_total, 2);
            v_import_ret_irpf := ROUND(v_base_total * (v_ret_irpf_pct / 100.0), 2);
            v_import_ret_gar := ROUND(v_base_total * (v_ret_gar_pct / 100.0), 2);
            v_liquid_total := ROUND(v_total_verifactu + v_suplerts_total - v_import_ret_irpf - v_import_ret_gar, 2);

            v_num_serie := COALESCE(
                NULLIF(TRIM(v_fac.num_serie_verifactu), ''),
                v_fac.serie || '-' || COALESCE(v_fac.exercici, EXTRACT(YEAR FROM NOW())::INT)::text || '-' || lpad(v_fac.numero_factura::text, 4, '0')
            );

            -- Substituir les línies de l'esborrany per la proposta canònica actualitzada
            DELETE FROM public.factures_linies
            WHERE factura_id = p_factura_id
              AND empresa_id = p_empresa_id;

            FOR v_lin IN SELECT * FROM jsonb_array_elements(p_linies)
            LOOP
                v_lin_id := gen_random_uuid();
                v_qty := ROUND(COALESCE((v_lin->>'quantitat')::NUMERIC, 1), 3);
                v_pvp := ROUND(COALESCE((v_lin->>'preu_venda_unitari')::NUMERIC, 0), 2);
                v_compte_pgc := LEFT(COALESCE(NULLIF(TRIM(v_lin->>'compte_pgc'), ''), '700000'), 10);
                IF LEFT(v_compte_pgc, 3) = '554' OR COALESCE(v_fac.es_inversio_subjecte_passiu, FALSE) THEN
                    v_iva_pct := 0.00;
                ELSE
                    v_iva_pct := ROUND(COALESCE((v_lin->>'tipus_iva')::NUMERIC, 21), 2);
                END IF;
                v_sub := ROUND(v_qty * v_pvp, 2);
                v_obra_id := NULLIF(v_lin->>'obra_id', '')::UUID;
                v_art_id := NULLIF(v_lin->>'article_id', '')::UUID;
                v_cost_hist := COALESCE((v_lin->>'cost_unitari_historic')::NUMERIC, 0.0000);

                IF v_cost_hist = 0 AND v_art_id IS NOT NULL THEN
                    SELECT COALESCE(NULLIF(a.pmp_actual, 0), NULLIF(a.preu_cost_mitja, 0), a.preu_cost, 0)
                    INTO v_cost_hist
                    FROM public.articles a
                    WHERE a.id = v_art_id AND a.empresa_id = p_empresa_id;
                    IF NOT FOUND THEN
                        v_cost_hist := 0.0000;
                    END IF;
                END IF;

                INSERT INTO public.factures_linies (
                    id,
                    empresa_id,
                    factura_id,
                    obra_id,
                    article_id,
                    concepte,
                    quantitat,
                    preu_venda_unitari,
                    tipus_iva,
                    subtotal,
                    compte_pgc,
                    quantitat_merma,
                    descompte_aplicat_pct,
                    cost_unitari_historic,
                    created_at
                )
                VALUES (
                    v_lin_id,
                    p_empresa_id,
                    p_factura_id,
                    v_obra_id,
                    v_art_id,
                    LEFT(COALESCE(v_lin->>'concepte', 'Servei tècnic'), 200),
                    v_qty,
                    v_pvp,
                    v_iva_pct,
                    v_sub,
                    v_compte_pgc,
                    0.00,
                    0.00,
                    v_cost_hist,
                    NOW()
                );

                v_linies_out := v_linies_out || jsonb_build_array(
                    jsonb_build_object(
                        'id', v_lin_id::text,
                        'obra_id', CASE WHEN v_obra_id IS NOT NULL THEN v_obra_id::text ELSE NULL END,
                        'article_id', CASE WHEN v_art_id IS NOT NULL THEN v_art_id::text ELSE NULL END,
                        'concepte', LEFT(COALESCE(v_lin->>'concepte', 'Servei tècnic'), 200),
                        'quantitat', v_qty,
                        'preu_venda_unitari', v_pvp,
                        'tipus_iva', v_iva_pct,
                        'subtotal', v_sub,
                        'compte_pgc', v_compte_pgc,
                        'cost_unitari_historic', v_cost_hist
                    )
                );
            END LOOP;

            UPDATE public.factures_capcalera
            SET num_serie_verifactu = v_num_serie,
                data_operacio = COALESCE(p_data_operacio, data_operacio),
                referencia_client = COALESCE(NULLIF(LEFT(TRIM(COALESCE(p_referencia_client, '')), 100), ''), referencia_client),
                base_imposable = v_base_total,
                quota_iva = v_iva_total,
                import_total_verifactu = v_total_verifactu,
                import_suplits = v_suplerts_total,
                import_retencio = v_import_ret_irpf,
                import_retencio_garantia_4308 = v_import_ret_gar,
                liquid_exigible = v_liquid_total,
                updated_at = NOW()
            WHERE id = p_factura_id
              AND empresa_id = p_empresa_id;

            v_sello := encode(
                sha256(
                    convert_to(
                        p_empresa_id::text || '|' || COALESCE(p_usuari_id::text, '') || '|EV-01|SYNC|' || v_num_serie || '|' || NOW()::text,
                        'UTF8'
                    )
                ),
                'hex'
            );
            INSERT INTO public.registre_esdeveniments_sif (
                id,
                empresa_id,
                codi_esdeveniment,
                usuari_id,
                descripcio,
                hash_sello,
                dades_event,
                data_creacio
            )
            VALUES (
                gen_random_uuid(),
                p_empresa_id,
                'EV-01',
                p_usuari_id,
                'Sincronització Esborrany Pre-factura ' || v_num_serie || ' des de les Ordres de Treball vinculades',
                v_sello,
                jsonb_build_object(
                    'factura_id', p_factura_id::text,
                    'rol_origen', v_ctx_rol,
                    'linies_count', jsonb_array_length(v_linies_out)
                ),
                NOW()
            );

            RETURN jsonb_build_object(
                'id', p_factura_id::text,
                'serie', v_fac.serie,
                'numero_factura', v_fac.numero_factura,
                'num_serie_verifactu', v_num_serie,
                'estat_document', 'ESBORRANY_PREFACTURA',
                'base_imposable', v_base_total,
                'quota_iva', v_iva_total,
                'import_suplits', v_suplerts_total,
                'import_retencio', v_import_ret_irpf,
                'import_retencio_garantia_4308', v_import_ret_gar,
                'liquid_exigible', v_liquid_total,
                'linies', v_linies_out
            );
        END;
        $$;
        """
    )

    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = 'sevalor_app') THEN
                GRANT EXECUTE ON FUNCTION public.sincronitzar_prefactura_ot_autoritzada(UUID, UUID, UUID, JSONB, DATE, TEXT) TO sevalor_app;
            END IF;
        END $$;
        """
    )


def downgrade() -> None:
    op.execute(
        """
        DROP FUNCTION IF EXISTS public.sincronitzar_prefactura_ot_autoritzada(UUID, UUID, UUID, JSONB, DATE, TEXT);
        """
    )
