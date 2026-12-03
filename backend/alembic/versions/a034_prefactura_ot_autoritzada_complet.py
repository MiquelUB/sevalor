"""a034: Completa crear_prefactura_ot_autoritzada (exercici, num_serie_verifactu, data_operacio, referencia_client, import_total_verifactu, compte_pgc i IVA agrupat per tipus Spec 007 RF-07).

Revision ID: a034_prefactura_ot_complet
Revises: a033_gps_sortida_arribada_ot
Create Date: 2026-12-03
"""

from typing import Sequence, Union

from alembic import op

revision: str = "a034_prefactura_ot_complet"
down_revision: Union[str, Sequence[str], None] = "a033_gps_sortida_arribada_ot"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        """
        CREATE OR REPLACE FUNCTION public.crear_prefactura_ot_autoritzada(
            p_empresa_id UUID,
            p_usuari_id UUID,
            p_ordre_treball_id UUID,
            p_data_emissio DATE,
            p_data_venciment DATE,
            p_linies JSONB
        )
        RETURNS JSONB
        LANGUAGE plpgsql
        SECURITY DEFINER
        SET search_path = public
        AS $$
        DECLARE
            v_ctx_emp TEXT := NULLIF(current_setting('app.current_empresa_id', true), '');
            v_ctx_rol TEXT := UPPER(COALESCE(NULLIF(current_setting('app.current_user_role', true), ''), ''));
            v_ot RECORD;
            v_exercici INT := EXTRACT(YEAR FROM p_data_emissio)::INT;
            v_serie_id UUID;
            v_num_pref INT;
            v_num_serie TEXT;
            v_factura_id UUID := gen_random_uuid();
            v_lin JSONB;
            v_qty NUMERIC(12, 3);
            v_pvp NUMERIC(10, 2);
            v_iva_pct NUMERIC(4, 2);
            v_sub NUMERIC(12, 2);
            v_compte_pgc TEXT;
            v_base_total NUMERIC(12, 2) := 0;
            v_iva_total NUMERIC(12, 2) := 0;
            v_liquid_total NUMERIC(12, 2) := 0;
            v_art_id UUID;
            v_cost_hist NUMERIC(12, 4);
            v_linies_out JSONB := '[]'::jsonb;
            v_lin_id UUID;
            v_sello TEXT;
        BEGIN
            IF v_ctx_emp IS NULL OR v_ctx_emp::uuid <> p_empresa_id THEN
                RAISE EXCEPTION 'TENANT_CONTEXT_MISMATCH' USING ERRCODE = '42501';
            END IF;
            IF v_ctx_rol NOT IN ('BOSS', 'SUPERADMIN', 'SECRETARIA', 'COMPTABILITAT', 'ENGINYER') THEN
                RAISE EXCEPTION 'ROLE_NOT_AUTHORIZED' USING ERRCODE = '42501';
            END IF;

            SELECT id, codi, client_id, estat, factura_id, data_finalitzacio_camp, data_planificacio
            INTO v_ot
            FROM public.ordres_treball
            WHERE id = p_ordre_treball_id
              AND empresa_id = p_empresa_id
            FOR UPDATE;

            IF NOT FOUND THEN
                RAISE EXCEPTION 'OT_NOT_FOUND' USING ERRCODE = 'P0002';
            END IF;
            IF v_ot.factura_id IS NOT NULL THEN
                RAISE EXCEPTION 'OT_ALREADY_INVOICED' USING ERRCODE = 'P0001';
            END IF;
            IF v_ot.client_id IS NULL THEN
                RAISE EXCEPTION 'OT_NO_CLIENT' USING ERRCODE = 'P0001';
            END IF;
            IF UPPER(COALESCE(v_ot.estat, '')) <> 'VALIDADA_PER_FACTURAR' THEN
                RAISE EXCEPTION 'OT_NOT_VALIDATED' USING ERRCODE = 'P0001';
            END IF;
            IF p_linies IS NULL OR jsonb_typeof(p_linies) <> 'array' OR jsonb_array_length(p_linies) = 0 THEN
                RAISE EXCEPTION 'PREFACTURA_EMPTY_LINES' USING ERRCODE = 'P0001';
            END IF;

            -- Bloqueig atòmic o alta de la sèrie PRE per a l'exercici
            SELECT id, ultim_numero
            INTO v_serie_id, v_num_pref
            FROM public.series_fiscals_verifactu
            WHERE empresa_id = p_empresa_id
              AND codi_serie = 'PRE'
              AND exercici = v_exercici
            FOR UPDATE;

            IF NOT FOUND THEN
                v_serie_id := gen_random_uuid();
                v_num_pref := 1;
                INSERT INTO public.series_fiscals_verifactu (
                    id, empresa_id, codi_serie, exercici, ultim_numero, ultim_hash_sha256
                )
                VALUES (
                    v_serie_id, p_empresa_id, 'PRE', v_exercici, v_num_pref, repeat('0', 64)
                );
            ELSE
                v_num_pref := v_num_pref + 1;
                UPDATE public.series_fiscals_verifactu
                SET ultim_numero = v_num_pref
                WHERE id = v_serie_id;
            END IF;

            v_num_serie := 'PRE-' || v_exercici::text || '-' || lpad(v_num_pref::text, 4, '0');

            -- Precalcular totals de capçalera agrupant la base per tipus d'IVA (Spec 007 RF-07)
            SELECT
                COALESCE(SUM(base_tipus), 0)::NUMERIC(12, 2),
                COALESCE(SUM(ROUND(base_tipus * (iva_pct / 100.0), 2)), 0)::NUMERIC(12, 2)
            INTO v_base_total, v_iva_total
            FROM (
                SELECT
                    ROUND(COALESCE((elem->>'tipus_iva')::NUMERIC, 21), 2) AS iva_pct,
                    SUM(
                        ROUND(
                            ROUND(COALESCE((elem->>'quantitat')::NUMERIC, 1), 3)
                            * ROUND(COALESCE((elem->>'preu_venda_unitari')::NUMERIC, 0), 2),
                            2
                        )
                    ) AS base_tipus
                FROM jsonb_array_elements(p_linies) AS elem
                GROUP BY ROUND(COALESCE((elem->>'tipus_iva')::NUMERIC, 21), 2)
            ) AS totals_per_iva;

            v_liquid_total := ROUND(v_base_total + v_iva_total, 2);

            -- Inserir capçalera exclusivament com ESBORRANY_PREFACTURA / Sèrie PRE (mai EMESA)
            INSERT INTO public.factures_capcalera (
                id,
                empresa_id,
                exercici,
                numero_factura,
                serie,
                num_serie_verifactu,
                tipus_factura,
                client_id,
                data_emissio,
                data_operacio,
                data_venciment,
                referencia_client,
                base_imposable,
                quota_iva,
                import_total_verifactu,
                import_retencio,
                import_suplits,
                import_retencio_garantia_4308,
                liquid_exigible,
                estat_cobrament,
                estat_enviament,
                estat_document,
                metode_pagament,
                es_inversio_subjecte_passiu,
                hash_anterior,
                hash_sha256,
                qr_verifactu_payload,
                created_at,
                updated_at
            )
            VALUES (
                v_factura_id,
                p_empresa_id,
                v_exercici,
                v_num_pref,
                'PRE',
                v_num_serie,
                'F1',
                v_ot.client_id,
                (p_data_emissio::TIMESTAMP AT TIME ZONE 'UTC'),
                COALESCE(v_ot.data_finalitzacio_camp, v_ot.data_planificacio),
                COALESCE(p_data_venciment, p_data_emissio),
                LEFT(v_ot.codi, 100),
                v_base_total,
                v_iva_total,
                v_liquid_total,
                0.00,
                0.00,
                0.00,
                v_liquid_total,
                'PENDENT',
                'ESBORRANY',
                'ESBORRANY_PREFACTURA',
                'TRANSFERENCIA',
                FALSE,
                NULL,
                'ESBORRANY_PREFACTURA',
                NULL,
                NOW(),
                NOW()
            );

            -- Inserir línies de la pre-factura respectant compte_pgc (705000 serveis / 700000 materials)
            FOR v_lin IN SELECT * FROM jsonb_array_elements(p_linies)
            LOOP
                v_lin_id := gen_random_uuid();
                v_qty := ROUND(COALESCE((v_lin->>'quantitat')::NUMERIC, 1), 3);
                v_pvp := ROUND(COALESCE((v_lin->>'preu_venda_unitari')::NUMERIC, 0), 2);
                v_iva_pct := ROUND(COALESCE((v_lin->>'tipus_iva')::NUMERIC, 21), 2);
                v_sub := ROUND(v_qty * v_pvp, 2);
                v_compte_pgc := LEFT(COALESCE(NULLIF(TRIM(v_lin->>'compte_pgc'), ''), '700000'), 10);
                v_art_id := NULLIF(v_lin->>'article_id', '')::UUID;
                v_cost_hist := 0.0000;

                IF v_art_id IS NOT NULL THEN
                    SELECT COALESCE(a.preu_cost, 0)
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
                    v_factura_id,
                    p_ordre_treball_id,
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
                        'concepte', LEFT(COALESCE(v_lin->>'concepte', 'Servei tècnic'), 200),
                        'quantitat', v_qty,
                        'preu_venda_unitari', v_pvp,
                        'tipus_iva', v_iva_pct,
                        'subtotal', v_sub,
                        'compte_pgc', v_compte_pgc
                    )
                );
            END LOOP;

            -- Actualitzar l'Ordre de Treball a PREFACTURADA vinculant la pre-factura creada
            UPDATE public.ordres_treball
            SET factura_id = v_factura_id,
                estat = 'PREFACTURADA',
                updated_at = NOW()
            WHERE id = p_ordre_treball_id
              AND empresa_id = p_empresa_id;

            -- Registrar esdeveniment SIF EV-01 (auditoria immutable)
            v_sello := encode(
                sha256(
                    convert_to(
                        p_empresa_id::text || '|' || COALESCE(p_usuari_id::text, '') || '|EV-01|' || v_num_serie || '|' || NOW()::text,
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
                'Creació Esborrany Pre-factura ' || v_num_serie || ' des de Fulla 360° (OT ' || v_ot.codi || ')',
                v_sello,
                jsonb_build_object(
                    'ordre_treball_id', p_ordre_treball_id::text,
                    'factura_id', v_factura_id::text,
                    'rol_origen', v_ctx_rol
                ),
                NOW()
            );

            RETURN jsonb_build_object(
                'id', v_factura_id::text,
                'exercici', v_exercici,
                'serie', 'PRE',
                'numero_factura', v_num_pref,
                'num_serie_verifactu', v_num_serie,
                'estat_document', 'ESBORRANY_PREFACTURA',
                'data_emissio', p_data_emissio::text,
                'data_venciment', COALESCE(p_data_venciment, p_data_emissio)::text,
                'base_imposable', v_base_total,
                'quota_iva', v_iva_total,
                'liquid_exigible', v_liquid_total,
                'ordre_treball_id', p_ordre_treball_id::text,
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
                GRANT EXECUTE ON FUNCTION public.crear_prefactura_ot_autoritzada(UUID, UUID, UUID, DATE, DATE, JSONB) TO sevalor_app;
            END IF;
        END $$;
        """
    )


def downgrade() -> None:
    op.execute(
        """
        CREATE OR REPLACE FUNCTION public.crear_prefactura_ot_autoritzada(
            p_empresa_id UUID,
            p_usuari_id UUID,
            p_ordre_treball_id UUID,
            p_data_emissio DATE,
            p_data_venciment DATE,
            p_linies JSONB
        )
        RETURNS JSONB
        LANGUAGE plpgsql
        SECURITY DEFINER
        SET search_path = public
        AS $$
        DECLARE
            v_ctx_emp TEXT := NULLIF(current_setting('app.current_empresa_id', true), '');
            v_ctx_rol TEXT := UPPER(COALESCE(NULLIF(current_setting('app.current_user_role', true), ''), ''));
            v_ot RECORD;
            v_exercici INT := EXTRACT(YEAR FROM p_data_emissio)::INT;
            v_serie_id UUID;
            v_num_pref INT;
            v_factura_id UUID := gen_random_uuid();
            v_lin JSONB;
            v_qty NUMERIC(12, 3);
            v_pvp NUMERIC(10, 2);
            v_iva_pct NUMERIC(4, 2);
            v_sub NUMERIC(12, 2);
            v_iva_lin NUMERIC(12, 2);
            v_base_total NUMERIC(12, 2) := 0;
            v_iva_total NUMERIC(12, 2) := 0;
            v_liquid_total NUMERIC(12, 2) := 0;
            v_art_id UUID;
            v_cost_hist NUMERIC(12, 4);
            v_linies_out JSONB := '[]'::jsonb;
            v_lin_id UUID;
            v_sello TEXT;
        BEGIN
            IF v_ctx_emp IS NULL OR v_ctx_emp::uuid <> p_empresa_id THEN
                RAISE EXCEPTION 'TENANT_CONTEXT_MISMATCH' USING ERRCODE = '42501';
            END IF;
            IF v_ctx_rol NOT IN ('BOSS', 'SUPERADMIN', 'SECRETARIA', 'COMPTABILITAT', 'ENGINYER') THEN
                RAISE EXCEPTION 'ROLE_NOT_AUTHORIZED' USING ERRCODE = '42501';
            END IF;

            SELECT id, codi, client_id, estat, factura_id
            INTO v_ot
            FROM public.ordres_treball
            WHERE id = p_ordre_treball_id
              AND empresa_id = p_empresa_id
            FOR UPDATE;

            IF NOT FOUND THEN
                RAISE EXCEPTION 'OT_NOT_FOUND' USING ERRCODE = 'P0002';
            END IF;
            IF v_ot.factura_id IS NOT NULL THEN
                RAISE EXCEPTION 'OT_ALREADY_INVOICED' USING ERRCODE = 'P0001';
            END IF;
            IF v_ot.client_id IS NULL THEN
                RAISE EXCEPTION 'OT_NO_CLIENT' USING ERRCODE = 'P0001';
            END IF;
            IF UPPER(COALESCE(v_ot.estat, '')) <> 'VALIDADA_PER_FACTURAR' THEN
                RAISE EXCEPTION 'OT_NOT_VALIDATED' USING ERRCODE = 'P0001';
            END IF;
            IF p_linies IS NULL OR jsonb_typeof(p_linies) <> 'array' OR jsonb_array_length(p_linies) = 0 THEN
                RAISE EXCEPTION 'PREFACTURA_EMPTY_LINES' USING ERRCODE = 'P0001';
            END IF;

            SELECT id, ultim_numero
            INTO v_serie_id, v_num_pref
            FROM public.series_fiscals_verifactu
            WHERE empresa_id = p_empresa_id
              AND codi_serie = 'PRE'
              AND exercici = v_exercici
            FOR UPDATE;

            IF NOT FOUND THEN
                v_serie_id := gen_random_uuid();
                v_num_pref := 1;
                INSERT INTO public.series_fiscals_verifactu (
                    id, empresa_id, codi_serie, exercici, ultim_numero, ultim_hash_sha256
                )
                VALUES (
                    v_serie_id, p_empresa_id, 'PRE', v_exercici, v_num_pref, repeat('0', 64)
                );
            ELSE
                v_num_pref := v_num_pref + 1;
                UPDATE public.series_fiscals_verifactu
                SET ultim_numero = v_num_pref
                WHERE id = v_serie_id;
            END IF;

            FOR v_lin IN SELECT * FROM jsonb_array_elements(p_linies)
            LOOP
                v_qty := ROUND(COALESCE((v_lin->>'quantitat')::NUMERIC, 1), 3);
                v_pvp := ROUND(COALESCE((v_lin->>'preu_venda_unitari')::NUMERIC, 0), 2);
                v_iva_pct := ROUND(COALESCE((v_lin->>'tipus_iva')::NUMERIC, 21), 2);
                v_sub := ROUND(v_qty * v_pvp, 2);
                v_iva_lin := ROUND(v_sub * (v_iva_pct / 100.0), 2);
                v_base_total := v_base_total + v_sub;
                v_iva_total := v_iva_total + v_iva_lin;
            END LOOP;
            v_liquid_total := ROUND(v_base_total + v_iva_total, 2);

            INSERT INTO public.factures_capcalera (
                id,
                empresa_id,
                numero_factura,
                serie,
                client_id,
                data_emissio,
                data_venciment,
                base_imposable,
                quota_iva,
                import_retencio,
                import_suplits,
                import_retencio_garantia_4308,
                liquid_exigible,
                estat_cobrament,
                estat_enviament,
                estat_document,
                metode_pagament,
                es_inversio_subjecte_passiu,
                hash_anterior,
                hash_sha256,
                qr_verifactu_payload,
                created_at,
                updated_at
            )
            VALUES (
                v_factura_id,
                p_empresa_id,
                v_num_pref,
                'PRE',
                v_ot.client_id,
                (p_data_emissio::TIMESTAMP AT TIME ZONE 'UTC'),
                COALESCE(p_data_venciment, p_data_emissio),
                v_base_total,
                v_iva_total,
                0.00,
                0.00,
                0.00,
                v_liquid_total,
                'PENDENT',
                'ESBORRANY',
                'ESBORRANY_PREFACTURA',
                'TRANSFERENCIA',
                FALSE,
                NULL,
                'ESBORRANY_PREFACTURA',
                NULL,
                NOW(),
                NOW()
            );

            FOR v_lin IN SELECT * FROM jsonb_array_elements(p_linies)
            LOOP
                v_lin_id := gen_random_uuid();
                v_qty := ROUND(COALESCE((v_lin->>'quantitat')::NUMERIC, 1), 3);
                v_pvp := ROUND(COALESCE((v_lin->>'preu_venda_unitari')::NUMERIC, 0), 2);
                v_iva_pct := ROUND(COALESCE((v_lin->>'tipus_iva')::NUMERIC, 21), 2);
                v_sub := ROUND(v_qty * v_pvp, 2);
                v_art_id := NULLIF(v_lin->>'article_id', '')::UUID;
                v_cost_hist := 0.0000;

                IF v_art_id IS NOT NULL THEN
                    SELECT COALESCE(a.preu_cost, 0)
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
                    v_factura_id,
                    p_ordre_treball_id,
                    v_art_id,
                    LEFT(COALESCE(v_lin->>'concepte', 'Servei tècnic'), 200),
                    v_qty,
                    v_pvp,
                    v_iva_pct,
                    v_sub,
                    '700000',
                    0.00,
                    0.00,
                    v_cost_hist,
                    NOW()
                );

                v_linies_out := v_linies_out || jsonb_build_array(
                    jsonb_build_object(
                        'id', v_lin_id::text,
                        'concepte', LEFT(COALESCE(v_lin->>'concepte', 'Servei tècnic'), 200),
                        'quantitat', v_qty,
                        'preu_venda_unitari', v_pvp,
                        'tipus_iva', v_iva_pct,
                        'subtotal', v_sub
                    )
                );
            END LOOP;

            UPDATE public.ordres_treball
            SET factura_id = v_factura_id,
                estat = 'PREFACTURADA',
                updated_at = NOW()
            WHERE id = p_ordre_treball_id
              AND empresa_id = p_empresa_id;

            v_sello := encode(
                sha256(
                    convert_to(
                        p_empresa_id::text || '|' || COALESCE(p_usuari_id::text, '') || '|EV-01|PRE-' || v_exercici::text || '-' || lpad(v_num_pref::text, 4, '0') || '|' || NOW()::text,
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
                'Creació Esborrany Pre-factura PRE-' || v_exercici::text || '-' || lpad(v_num_pref::text, 4, '0') || ' des de Fulla 360° (OT ' || v_ot.codi || ')',
                v_sello,
                jsonb_build_object(
                    'ordre_treball_id', p_ordre_treball_id::text,
                    'factura_id', v_factura_id::text,
                    'rol_origen', v_ctx_rol
                ),
                NOW()
            );

            RETURN jsonb_build_object(
                'id', v_factura_id::text,
                'serie', 'PRE',
                'numero_factura', v_num_pref,
                'estat_document', 'ESBORRANY_PREFACTURA',
                'data_emissio', p_data_emissio::text,
                'data_venciment', COALESCE(p_data_venciment, p_data_emissio)::text,
                'base_imposable', v_base_total,
                'quota_iva', v_iva_total,
                'liquid_exigible', v_liquid_total,
                'ordre_treball_id', p_ordre_treball_id::text,
                'linies', v_linies_out
            );
        END;
        $$;
        """
    )
