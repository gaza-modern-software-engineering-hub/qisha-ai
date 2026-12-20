-- S2-BL-011 report snapshot and released-cell ledger. Disposable only.
DO $$
BEGIN
    IF current_database() <> 'qisha_f05_03_test'
       OR current_setting('cluster_name') <> 'qisha_f05_03_disposable'
       OR inet_server_addr() IS DISTINCT FROM '127.0.0.1'::inet THEN
        RAISE EXCEPTION 'Disposable instance required';
    END IF;
END $$;
CREATE SCHEMA IF NOT EXISTS gov AUTHORIZATION qisha_f05_03_owner;
SET ROLE qisha_f05_03_owner;
CREATE TABLE gov.report_snapshot (
    tenant_id uuid NOT NULL,
    id text NOT NULL CHECK (id ~ '^report-[0-9a-f]{32}$'),
    cohort_id text NOT NULL,
    report_type text NOT NULL
        CHECK (report_type IN ('decision_loop', 'cohort')),
    calculation_run_id text NOT NULL,
    loop_id text,
    state text NOT NULL
        CHECK (state IN ('available', 'unavailable', 'withheld')),
    history_epoch text NOT NULL,
    projection_digest text
        CHECK (projection_digest ~ '^[0-9a-f]{64}$'),
    projection jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, id),
    CHECK ((report_type = 'decision_loop') = (loop_id IS NOT NULL)),
    CHECK (projection ->> 'id' = id),
    CHECK (projection ->> 'state' = state),
    CHECK (state <> 'withheld'
           OR projection = jsonb_build_object(
               'id', id, 'state', 'withheld')),
    CHECK (projection::text !~ '"[0-9a-fA-F]{64}"'),
    CHECK (NOT (projection ? 'export'))
);
CREATE TABLE gov.released_cell_ledger (
    tenant_id uuid NOT NULL,
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    report_id text NOT NULL,
    cohort_id text NOT NULL,
    semantic_cell text NOT NULL,
    history_epoch text NOT NULL,
    projection_digest text NOT NULL
        CHECK (projection_digest ~ '^[0-9a-f]{64}$'),
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, id),
    UNIQUE (tenant_id, report_id, semantic_cell, history_epoch),
    FOREIGN KEY (tenant_id, report_id)
        REFERENCES gov.report_snapshot (tenant_id, id)
);
ALTER TABLE gov.report_snapshot ENABLE ROW LEVEL SECURITY;
ALTER TABLE gov.report_snapshot FORCE ROW LEVEL SECURITY;
ALTER TABLE gov.released_cell_ledger ENABLE ROW LEVEL SECURITY;
ALTER TABLE gov.released_cell_ledger FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant ON gov.report_snapshot TO qisha_app
    USING (tenant_id = app.current_tenant())
    WITH CHECK (tenant_id = app.current_tenant());
CREATE POLICY owner_all ON gov.report_snapshot
    TO qisha_f05_03_owner USING (true) WITH CHECK (true);
CREATE POLICY tenant ON gov.released_cell_ledger TO qisha_app
    USING (tenant_id = app.current_tenant())
    WITH CHECK (tenant_id = app.current_tenant());
CREATE POLICY owner_all ON gov.released_cell_ledger
    TO qisha_f05_03_owner USING (true) WITH CHECK (true);
CREATE FUNCTION gov.guard_report_snapshot()
RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
SET search_path = gov, pg_temp AS $$
BEGIN
    IF NEW.state <> 'withheld' AND (
        NEW.projection_digest IS NULL OR NOT (
        NEW.projection ?& ARRAY[
            'id','state','report_type','context','versions',
            'source_refs','denominators','metrics','exclusions',
            'labels','rows']
        AND NEW.projection ->> 'report_type' = NEW.report_type
        AND NEW.projection #>> '{context,calculation_run_id}'
            = NEW.calculation_run_id
        AND NEW.projection #>> '{context,cohort_id}' = NEW.cohort_id
        AND NEW.projection -> 'denominators' ?& ARRAY['E','K','V','A']
        AND NEW.projection -> 'metrics' ?& ARRAY[
            'pair_coverage_pct','evidence_coverage_pct',
            'attainment_pct','missing_or_insufficient']
        AND NEW.projection -> 'versions' ?& ARRAY[
            'roster','definitions','instrument']
        AND jsonb_typeof(NEW.projection -> 'source_refs') = 'array'
        AND jsonb_array_length(NEW.projection -> 'source_refs') > 0
        AND jsonb_typeof(NEW.projection -> 'rows') = 'array'
        AND NOT EXISTS (
            SELECT 1 FROM jsonb_object_keys(NEW.projection) AS k
            WHERE k NOT IN (
                'id','state','report_type','context','versions',
                'source_refs','denominators','metrics','exclusions',
                'labels','rows','decision_traces'))
        AND NEW.projection::text !~ ':\s*null|\[\s*null|,\s*null\s*[]}]'
        AND (NEW.report_type = 'decision_loop'
             OR NOT (NEW.projection ? 'decision_traces'))
        AND NOT EXISTS (
            SELECT 1
            FROM jsonb_each(NEW.projection -> 'denominators') AS c
            WHERE c.key NOT IN ('E','K','V','A')
               OR NOT (
                   c.value = '{"state":"withheld"}'::jsonb
                   OR (c.value ->> 'state' = 'available'
                       AND jsonb_typeof(c.value -> 'n') = 'number'
                       AND (c.value ->> 'n')::integer >= 5
                       AND c.value ?& ARRAY['n','state']
                       AND NOT EXISTS (
                           SELECT 1 FROM jsonb_object_keys(c.value) k
                           WHERE k NOT IN ('n','state')))))
        AND NOT EXISTS (
            SELECT 1
            FROM jsonb_each(NEW.projection -> 'metrics') AS m
            WHERE m.key NOT IN (
                    'pair_coverage_pct','evidence_coverage_pct',
                    'attainment_pct','missing_or_insufficient')
               OR m.value ->> 'state' NOT IN (
                    'available','unavailable','withheld')
               OR EXISTS (
                    SELECT 1 FROM jsonb_object_keys(m.value) k
                    WHERE k NOT IN (
                        'state','exact','unit','display',
                        'display_text','n')))
        AND NOT EXISTS (
            SELECT 1
            FROM jsonb_array_elements(
                COALESCE(NEW.projection -> 'decision_traces',
                         '[]'::jsonb)) AS t
            WHERE t ->> 'state' NOT IN (
                    'pending_review','pending_reviewer','accepted','modified',
                    'rejected','needs_re_review','closed')
               OR EXISTS (
                    SELECT 1 FROM jsonb_object_keys(t) k
                    WHERE k NOT IN (
                        'draft_id','state','decision_id','action_id',
                        'follow_up_id','follow_up_label'))
               OR (t ->> 'state' = 'rejected'
                   AND (t ? 'action_id' OR t ? 'follow_up_id'
                        OR t ? 'follow_up_label'))
               OR (t ->> 'state' NOT IN ('pending_review','pending_reviewer')
                   AND NOT (t ? 'decision_id'))
               OR (t ->> 'state' IN ('pending_review','pending_reviewer')
                   AND (t ? 'decision_id' OR t ? 'action_id'
                        OR t ? 'follow_up_id'
                        OR t ? 'follow_up_label'))
               OR jsonb_typeof(t -> 'draft_id') <> 'string'
               OR t ->> 'draft_id' !~
                    '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'
               OR (t ? 'decision_id' AND t ->> 'decision_id' !~
                    '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$')
               OR (t ? 'action_id' AND t ->> 'action_id'
                    !~ '^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$')
               OR (t ? 'follow_up_id' AND t ->> 'follow_up_id'
                    !~ '^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$')
               OR (t ? 'follow_up_label'
                   AND t ->> 'follow_up_label' NOT IN (
                    'descriptive','inconclusive','no_data'))
               OR (t ->> 'state' = 'needs_re_review'
                   AND (t ? 'action_id' OR t ? 'follow_up_id'
                        OR t ? 'follow_up_label'))
               OR (t ? 'follow_up_label'
                   AND NOT (t ? 'action_id'
                            AND t ? 'follow_up_id'))
               OR (t ? 'follow_up_id' AND NOT (t ? 'action_id')))
        AND NOT EXISTS (
            SELECT 1 FROM jsonb_object_keys(
                NEW.projection -> 'context') AS k
            WHERE k NOT IN (
                'calculation_run_id','cohort_id','skill_code',
                'period','result_status','temporal_state'))
        AND NOT EXISTS (
            SELECT 1 FROM jsonb_object_keys(
                NEW.projection -> 'versions') AS k
            WHERE k NOT IN (
                'roster','definitions','instrument','target','skill'))
        AND NOT EXISTS (
            SELECT 1 FROM jsonb_object_keys(
                NEW.projection -> 'labels') AS k
            WHERE k NOT IN (
                'pair_coverage_pct','evidence_coverage_pct',
                'attainment_pct','missing_or_insufficient',
                'withheld','unavailable'))
        AND NOT EXISTS (
            SELECT 1 FROM jsonb_each(
                NEW.projection -> 'exclusions') AS x
            WHERE x.key NOT IN (
                    'EX-AMBIGUOUS-DECIMAL','EX-APPLICABILITY-INVALID',
                    'EX-APPLICABILITY-MISSING',
                    'EX-ATTEMPT-TIE-SUSPENDED',
                    'EX-CONFLICT-QUARANTINE','EX-DUP-IDENTICAL',
                    'EX-INVALID-RANGE','EX-INVALID-VALUE',
                    'EX-MISSING-POST','EX-MISSING-PRE',
                    'EX-NO-POLICY-MULTI-ATTEMPT','EX-NOT-ELIGIBLE',
                    'EX-OVERLAPPING-GROUPS','EX-POST-VERSION-MISMATCH',
                    'EX-PRE-INCOMPATIBLE','EX-SKILL-COVERAGE')
               OR NOT (
                    x.value = '{"state":"withheld"}'::jsonb
                    OR (x.value ->> 'state' = 'available'
                        AND x.value ?& ARRAY['n','state']
                        AND jsonb_typeof(x.value -> 'n') = 'number'
                        AND (x.value ->> 'n')::integer >= 5
                        AND NOT EXISTS (
                            SELECT 1 FROM jsonb_object_keys(x.value) k
                            WHERE k NOT IN ('n','state')))))
        AND NOT EXISTS (
            SELECT 1 FROM jsonb_each(
                NEW.projection -> 'metrics') AS m
            WHERE (m.value ->> 'state' = 'withheld'
                   AND m.value <> '{"state":"withheld"}'::jsonb)
               OR (m.value ->> 'state' = 'unavailable'
                   AND EXISTS (
                       SELECT 1 FROM jsonb_object_keys(m.value) k
                       WHERE k NOT IN ('state','unit'))))
        AND NOT EXISTS (
            SELECT 1 FROM jsonb_array_elements(
                NEW.projection -> 'rows') AS r
            WHERE NOT (
                r = '{"state":"withheld"}'::jsonb
                OR (r ?& ARRAY['row_id','denominators','metrics']
                    AND r ->> 'row_id'
                        ~ '^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$'
                    AND r -> 'denominators' ?& ARRAY['E','K','V','A']
                    AND r -> 'metrics' ?& ARRAY[
                        'pair_coverage_pct','evidence_coverage_pct',
                        'attainment_pct','missing_or_insufficient']
                    AND NOT EXISTS (
                        SELECT 1 FROM jsonb_object_keys(r) k
                        WHERE k NOT IN (
                            'row_id','denominators','metrics'))
                    AND NOT EXISTS (
                        SELECT 1 FROM jsonb_each(
                            r -> 'denominators') AS c
                        WHERE c.key NOT IN ('E','K','V','A')
                           OR NOT (
                               c.value = '{"state":"withheld"}'::jsonb
                               OR (c.value ->> 'state' = 'available'
                                   AND c.value ?& ARRAY['n','state']
                                   AND jsonb_typeof(c.value -> 'n')
                                       = 'number'
                                   AND (c.value ->> 'n')::integer >= 5
                                   AND NOT EXISTS (
                                       SELECT 1 FROM
                                           jsonb_object_keys(c.value) k
                                       WHERE k NOT IN ('n','state'))))))))
        AND NEW.projection #>> '{context,result_status}' IN (
            'OK','NO_APPROVED_TARGET','RAW_UNITS_ONLY')
        AND NEW.projection #>> '{context,temporal_state}' = 'current'
        AND NEW.projection #>> '{context,skill_code}'
            ~ '^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$'
        AND NEW.projection #>> '{context,period}'
            ~ '^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$'
        AND NEW.projection -> 'context' ?& ARRAY[
            'calculation_run_id','cohort_id','skill_code','period',
            'result_status','temporal_state']
        AND NEW.projection -> 'labels' ?& ARRAY[
            'pair_coverage_pct','evidence_coverage_pct',
            'attainment_pct','missing_or_insufficient','withheld',
            'unavailable']
        AND NEW.projection -> 'denominators' ?& ARRAY['E','K','V','A']
        AND NEW.projection -> 'metrics' ?& ARRAY[
            'pair_coverage_pct','evidence_coverage_pct',
            'attainment_pct','missing_or_insufficient']
        AND NOT EXISTS (
            SELECT 1 FROM jsonb_each_text(
                NEW.projection -> 'versions') AS v
            WHERE v.value !~ '^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$'
               OR v.value ~ '^[0-9a-fA-F]{64}$')
        AND NOT EXISTS (
            SELECT 1 FROM jsonb_array_elements_text(
                NEW.projection -> 'source_refs') AS r
            WHERE r !~ '^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$'
               OR r ~ '^[0-9a-fA-F]{64}$')
        AND NOT EXISTS (
            SELECT 1 FROM jsonb_each_text(
                NEW.projection -> 'labels') AS l
            WHERE l.value NOT IN (
                'Pair coverage','Evidence coverage','Attainment',
                'Missing or insufficient','Suppressed for privacy',
                'Unavailable','تغطية الأزواج','تغطية الدليل',
                'البلوغ','المفقود أو غير الكافي',
                'محجوب لحماية الخصوصية','غير متاح'))
        AND NOT EXISTS (
            SELECT 1 FROM jsonb_each(
                NEW.projection -> 'metrics') AS m
            WHERE (m.key <> 'missing_or_insufficient'
                   AND m.value ->> 'state' = 'available'
                   AND NOT (m.value ?& ARRAY[
                        'exact','unit','display','display_text','state']
                        AND m.value ->> 'unit' = '%'
                        AND m.value ->> 'exact'
                            ~ '^-?[0-9]+(/[0-9]+)?$'
                        AND m.value ->> 'display'
                            ~ '^-?[0-9]+\.[0-9]{2}$'
                        AND (m.value ->> 'display_text'
                            ~ '^-?[0-9]+\.[0-9]{2}%$'
                        OR m.value ->> 'display_text'
                            ~ '^[٠-٩]+٫[٠-٩]{2}٪$')))
               OR (m.key <> 'missing_or_insufficient'
                   AND m.value ->> 'state' = 'available'
                   AND abs((m.value ->> 'display')::numeric
                       - CASE WHEN position('/' in
                                m.value ->> 'exact') > 0
                              THEN split_part(
                                    m.value ->> 'exact','/',1)::numeric
                                   / split_part(
                                    m.value ->> 'exact','/',2)::numeric
                              ELSE (m.value ->> 'exact')::numeric
                         END) > 0.005)
               OR (m.key <> 'missing_or_insufficient'
                   AND m.value ->> 'state' = 'available'
                   AND m.value ->> 'display_text' NOT IN (
                        (m.value ->> 'display') || '%',
                        translate(m.value ->> 'display',
                            '0123456789.',
                            '٠١٢٣٤٥٦٧٨٩٫') || '٪'))
               OR (m.key <> 'missing_or_insufficient'
                   AND m.value ->> 'state' = 'available'
                   AND m.value ? 'n')
               OR (m.value ->> 'state' = 'unavailable'
                   AND COALESCE(m.value ->> 'unit',
                        CASE WHEN m.key='missing_or_insufficient'
                             THEN 'count' ELSE '%' END)
                       <> CASE WHEN m.key='missing_or_insufficient'
                               THEN 'count' ELSE '%' END)
               OR (m.key = 'missing_or_insufficient'
                   AND m.value ->> 'state' = 'available'
                   AND NOT (m.value ?& ARRAY['n','state']
                            AND NOT (m.value ? 'exact')
                            AND NOT (m.value ? 'display')
                            AND NOT (m.value ? 'unit')
                            AND NOT (m.value ? 'display_text')
                            AND jsonb_typeof(m.value -> 'n')
                                = 'number'
                            AND (m.value ->> 'n')::integer >= 0)))
        AND NOT EXISTS (
            SELECT 1
            FROM jsonb_array_elements(
                NEW.projection -> 'rows') AS r
            CROSS JOIN LATERAL jsonb_each(
                COALESCE(r -> 'metrics', '{}'::jsonb)) AS m
            WHERE r <> '{"state":"withheld"}'::jsonb
              AND (m.key NOT IN (
                    'pair_coverage_pct','evidence_coverage_pct',
                    'attainment_pct','missing_or_insufficient')
                   OR m.value ->> 'state' NOT IN (
                    'available','unavailable','withheld')
                   OR EXISTS (
                        SELECT 1 FROM jsonb_object_keys(m.value) k
                        WHERE k NOT IN (
                            'state','exact','unit','display',
                            'display_text','n'))
                   OR (m.value ->> 'state' = 'withheld'
                       AND m.value <> '{"state":"withheld"}'::jsonb)
                   OR (m.value ->> 'state' = 'unavailable'
                       AND (EXISTS (
                           SELECT 1 FROM jsonb_object_keys(m.value) k
                           WHERE k NOT IN ('state','unit'))
                            OR COALESCE(m.value ->> 'unit','%')
                                NOT IN ('%','count')))
                   OR (m.key <> 'missing_or_insufficient'
                       AND m.value ->> 'state' = 'available'
                       AND (m.value ? 'n'
                            OR m.value ->> 'display_text' !~
                                '^-?[0-9]+\.[0-9]{2}%$'
                            AND m.value ->> 'display_text' !~
                                '^[٠-٩]+٫[٠-٩]{2}٪$'))
                   OR (m.key <> 'missing_or_insufficient'
                       AND m.value ->> 'state' = 'available'
                       AND NOT (m.value ?& ARRAY[
                            'exact','unit','display','display_text',
                            'state']
                            AND m.value ->> 'unit' = '%'
                            AND m.value ->> 'exact'
                                ~ '^-?[0-9]+(/[0-9]+)?$'
                            AND m.value ->> 'display'
                                ~ '^-?[0-9]+\.[0-9]{2}$'))
                   OR (m.key <> 'missing_or_insufficient'
                       AND m.value ->> 'state' = 'available'
                       AND abs((m.value ->> 'display')::numeric
                           - CASE WHEN position('/' in
                                    m.value ->> 'exact') > 0
                                  THEN split_part(
                                        m.value ->> 'exact','/',1)::numeric
                                       / split_part(
                                        m.value ->> 'exact','/',2)::numeric
                                  ELSE (m.value ->> 'exact')::numeric
                             END) > 0.005)
                   OR (m.key = 'missing_or_insufficient'
                       AND m.value ->> 'state' = 'available'
                       AND NOT (m.value ?& ARRAY['n','state']
                                AND NOT (m.value ? 'exact')
                                AND NOT (m.value ? 'unit')
                                AND NOT (m.value ? 'display')
                                AND NOT (m.value ? 'display_text')
                                AND jsonb_typeof(m.value -> 'n')
                                    = 'number'
                                AND (m.value ->> 'n')::integer
                                    >= 0))))
        AND (NEW.projection -> 'labels' =
                '{"pair_coverage_pct":"Pair coverage","evidence_coverage_pct":"Evidence coverage","attainment_pct":"Attainment","missing_or_insufficient":"Missing or insufficient","withheld":"Suppressed for privacy","unavailable":"Unavailable"}'::jsonb
             OR NEW.projection -> 'labels' =
                '{"pair_coverage_pct":"تغطية الأزواج","evidence_coverage_pct":"تغطية الدليل","attainment_pct":"البلوغ","missing_or_insufficient":"المفقود أو غير الكافي","withheld":"محجوب لحماية الخصوصية","unavailable":"غير متاح"}'::jsonb)
        AND jsonb_array_length(NEW.projection -> 'source_refs')
            BETWEEN 1 AND 32
        AND (NOT (NEW.projection ? 'decision_traces')
             OR jsonb_array_length(
                    NEW.projection -> 'decision_traces') >= 1)
        AND (SELECT count(*) = count(DISTINCT t ->> 'draft_id')
             FROM jsonb_array_elements(COALESCE(
                NEW.projection -> 'decision_traces','[]'::jsonb)) t)
        AND (NEW.state <> 'unavailable' OR (
            NEW.projection -> 'denominators' =
                '{"E":{"state":"withheld"},"K":{"state":"withheld"},"V":{"state":"withheld"},"A":{"state":"withheld"}}'::jsonb
            AND NOT EXISTS (
                SELECT 1 FROM jsonb_each(
                    NEW.projection -> 'metrics') mm
                WHERE mm.value ->> 'state' <> 'unavailable')))
        AND (CASE WHEN NEW.projection #>> '{denominators,E,state}'
                        = 'available'
                   AND NEW.projection #>> '{denominators,K,state}'
                        = 'available'
                  THEN (NEW.projection #>> '{denominators,K,n}')::int
                       <= (NEW.projection #>> '{denominators,E,n}')::int
                  ELSE true END)
        AND (CASE WHEN NEW.projection #>> '{denominators,E,state}'
                        = 'available'
                   AND NEW.projection #>> '{denominators,V,state}'
                        = 'available'
                  THEN (NEW.projection #>> '{denominators,V,n}')::int
                       <= (NEW.projection #>> '{denominators,E,n}')::int
                  ELSE true END)
        AND (CASE WHEN NEW.projection #>> '{denominators,V,state}'
                        = 'available'
                   AND NEW.projection #>> '{denominators,A,state}'
                        = 'available'
                  THEN (NEW.projection #>> '{denominators,A,n}')::int
                       <= (NEW.projection #>> '{denominators,V,n}')::int
                  ELSE true END)
        AND (NEW.projection #>> '{metrics,pair_coverage_pct,state}'
                <> 'available' OR (
            NEW.projection #>> '{denominators,E,state}' = 'available'
            AND NEW.projection #>> '{denominators,K,state}'
                = 'available'))
        AND (NEW.projection #>> '{metrics,evidence_coverage_pct,state}'
                <> 'available' OR (
            NEW.projection #>> '{denominators,E,state}' = 'available'
            AND NEW.projection #>> '{denominators,V,state}'
                = 'available'))
        AND (NEW.projection #>> '{metrics,attainment_pct,state}'
                <> 'available' OR (
            NEW.projection #>> '{denominators,V,state}' = 'available'
            AND NEW.projection #>> '{denominators,A,state}'
                = 'available'
            AND NEW.projection #>> '{context,result_status}' = 'OK'))
        AND (NEW.projection #>>
                '{metrics,missing_or_insufficient,state}'
                <> 'available' OR (
            NEW.projection #>> '{denominators,E,state}' = 'available'
            AND NEW.projection #>> '{denominators,V,state}'
                = 'available'
            AND (NEW.projection #>>
                    '{metrics,missing_or_insufficient,n}')::int
                = (NEW.projection #>> '{denominators,E,n}')::int
                  - (NEW.projection #>> '{denominators,V,n}')::int))

        AND (NEW.projection #>> '{metrics,pair_coverage_pct,state}'
                <> 'available' OR abs(
            CASE WHEN position('/' in NEW.projection #>>
                    '{metrics,pair_coverage_pct,exact}') > 0
                 THEN split_part(NEW.projection #>>
                        '{metrics,pair_coverage_pct,exact}','/',1)::numeric
                      / split_part(NEW.projection #>>
                        '{metrics,pair_coverage_pct,exact}','/',2)::numeric
                 ELSE (NEW.projection #>>
                        '{metrics,pair_coverage_pct,exact}')::numeric END
            - 100.0 * (NEW.projection #>>
                        '{denominators,K,n}')::numeric
              / (NEW.projection #>>
                        '{denominators,E,n}')::numeric)
            <= 0.005)
        AND (NEW.projection #>> '{metrics,evidence_coverage_pct,state}'
                <> 'available' OR abs(
            CASE WHEN position('/' in NEW.projection #>>
                    '{metrics,evidence_coverage_pct,exact}') > 0
                 THEN split_part(NEW.projection #>>
                        '{metrics,evidence_coverage_pct,exact}','/',1)::numeric
                      / split_part(NEW.projection #>>
                        '{metrics,evidence_coverage_pct,exact}','/',2)::numeric
                 ELSE (NEW.projection #>>
                        '{metrics,evidence_coverage_pct,exact}')::numeric END
            - 100.0 * (NEW.projection #>>
                        '{denominators,V,n}')::numeric
              / (NEW.projection #>>
                        '{denominators,E,n}')::numeric)
            <= 0.005)
        AND (NEW.projection #>> '{metrics,attainment_pct,state}'
                <> 'available' OR abs(
            CASE WHEN position('/' in NEW.projection #>>
                    '{metrics,attainment_pct,exact}') > 0
                 THEN split_part(NEW.projection #>>
                        '{metrics,attainment_pct,exact}','/',1)::numeric
                      / split_part(NEW.projection #>>
                        '{metrics,attainment_pct,exact}','/',2)::numeric
                 ELSE (NEW.projection #>>
                        '{metrics,attainment_pct,exact}')::numeric END
            - 100.0 * (NEW.projection #>>
                        '{denominators,A,n}')::numeric
              / (NEW.projection #>>
                        '{denominators,V,n}')::numeric)
            <= 0.005)
        AND (NEW.projection #>> '{context,result_status}' = 'OK' OR (
            NEW.projection #>> '{denominators,V,state}' = 'withheld'
            AND NEW.projection #>> '{denominators,A,state}'
                = 'withheld'
            AND NEW.projection #>>
                    '{metrics,evidence_coverage_pct,state}'
                <> 'available'
            AND NEW.projection #>> '{metrics,attainment_pct,state}'
                <> 'available'))
        AND (NEW.projection #>>
                '{metrics,missing_or_insufficient,state}'
                <> 'available'
             OR (NEW.projection #>>
                    '{metrics,missing_or_insufficient,n}')::int = 0
             OR (NEW.projection #>>
                    '{metrics,missing_or_insufficient,n}')::int >= 5)
        AND (SELECT count(*) = count(DISTINCT t ->> 'decision_id')
             FROM jsonb_array_elements(COALESCE(
                NEW.projection -> 'decision_traces','[]'::jsonb)) t
             WHERE t ? 'decision_id')
        AND NOT EXISTS (
            SELECT 1 FROM jsonb_array_elements(COALESCE(
                NEW.projection -> 'decision_traces','[]'::jsonb)) t
            WHERE (t ? 'follow_up_id')
                  <> (t ? 'follow_up_label'))
        AND (SELECT COALESCE(bool_and(
                (arr[i] ->> 'draft_id')
                < (arr[i+1] ->> 'draft_id')), true)
             FROM (SELECT array_agg(t ORDER BY ord) AS arr
                   FROM jsonb_array_elements(COALESCE(
                        NEW.projection -> 'decision_traces',
                        '[]'::jsonb))
                        WITH ORDINALITY AS e(t,ord)) q,
                  generate_series(1,
                    GREATEST(array_length(arr,1)-1,0)) i)

        AND (NEW.projection #>> '{context,result_status}' = 'OK'
             OR NEW.state = 'unavailable')
        AND NOT EXISTS (
            SELECT 1 FROM (VALUES ('E','K'),('E','V'),('V','A'))
                AS pair(a,b)
            WHERE NEW.projection #>> ARRAY['denominators',a,'state']
                    = 'available'
              AND NEW.projection #>> ARRAY['denominators',b,'state']
                    = 'available'
              AND (NEW.projection #>>
                        ARRAY['denominators',a,'n'])::int
                  - (NEW.projection #>>
                        ARRAY['denominators',b,'n'])::int
                  BETWEEN 1 AND 4)
        AND NOT EXISTS (
            SELECT 1 FROM jsonb_array_elements(
                NEW.projection -> 'rows') r
            WHERE r <> '{"state":"withheld"}'::jsonb
              AND ((r #>> '{metrics,missing_or_insufficient,state}'
                        = 'available'
                    AND (r #>>
                        '{metrics,missing_or_insufficient,n}')::int
                        BETWEEN 1 AND 4)
                   OR (r #>> '{metrics,pair_coverage_pct,state}'
                        = 'available'
                       AND (r #>> '{denominators,E,state}'
                            <> 'available'
                            OR r #>> '{denominators,K,state}'
                                <> 'available'))
                   OR (r #>> '{metrics,evidence_coverage_pct,state}'
                        = 'available'
                       AND (r #>> '{denominators,E,state}'
                            <> 'available'
                            OR r #>> '{denominators,V,state}'
                                <> 'available'))
                   OR (r #>> '{metrics,attainment_pct,state}'
                        = 'available'
                       AND (r #>> '{denominators,V,state}'
                            <> 'available'
                            OR r #>> '{denominators,A,state}'
                                <> 'available'))))

        AND NEW.projection #>> '{context,calculation_run_id}'
            ~ '^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$'
        AND NEW.projection #>> '{context,cohort_id}'
            ~ '^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$'
        AND (NEW.state <> 'unavailable' OR (
            jsonb_array_length(NEW.projection -> 'rows') = 0
            AND NOT (NEW.projection ? 'decision_traces')
            AND NOT EXISTS (
                SELECT 1 FROM jsonb_each(
                    NEW.projection -> 'exclusions') x
                WHERE x.value <> '{"state":"withheld"}'::jsonb)))
        AND NOT EXISTS (
            SELECT 1 FROM jsonb_array_elements(
                NEW.projection -> 'rows') r
            WHERE r <> '{"state":"withheld"}'::jsonb
              AND ((r #>> '{denominators,K,state}' = 'available'
                    AND r #>> '{denominators,E,state}' = 'available'
                    AND (r #>> '{denominators,K,n}')::int
                        > (r #>> '{denominators,E,n}')::int)
                   OR (r #>> '{metrics,missing_or_insufficient,state}'
                        = 'available'
                       AND (r #>> '{denominators,E,state}'
                            <> 'available'
                            OR r #>> '{denominators,V,state}'
                                <> 'available'
                            OR (r #>>
                                '{metrics,missing_or_insufficient,n}')::int
                                <> (r #>> '{denominators,E,n}')::int
                                   - (r #>>
                                        '{denominators,V,n}')::int))
                   OR EXISTS (
                        SELECT 1 FROM (VALUES ('E','K'),('E','V'),
                                              ('V','A')) pair(a,b)
                        WHERE r #>> ARRAY['denominators',a,'state']
                                = 'available'
                          AND r #>> ARRAY['denominators',b,'state']
                                = 'available'
                          AND (r #>> ARRAY['denominators',a,'n'])::int
                              - (r #>>
                                    ARRAY['denominators',b,'n'])::int
                              BETWEEN 1 AND 4)))

        AND NOT EXISTS (
            SELECT 1 FROM (VALUES ('E','K'),('E','V'),('V','A'))
                AS pair(a,b)
            WHERE NEW.projection #>> ARRAY['denominators',a,'state']
                    = 'available'
              AND NEW.projection #>> ARRAY['denominators',b,'state']
                    = 'withheld'
              AND (NEW.projection #>>
                        ARRAY['denominators',a,'n'])::int <= 9)
        AND (SELECT count(*) = count(DISTINCT r ->> 'row_id')
             FROM jsonb_array_elements(
                NEW.projection -> 'rows') r
             WHERE r ? 'row_id')
        AND NOT EXISTS (
            SELECT 1 FROM jsonb_array_elements(
                NEW.projection -> 'rows') r
            WHERE r <> '{"state":"withheld"}'::jsonb
              AND ((r #>> '{denominators,V,state}' = 'available'
                    AND r #>> '{denominators,E,state}' = 'available'
                    AND (r #>> '{denominators,V,n}')::int
                        > (r #>> '{denominators,E,n}')::int)
                   OR (r #>> '{denominators,A,state}' = 'available'
                       AND r #>> '{denominators,V,state}'
                            = 'available'
                       AND (r #>> '{denominators,A,n}')::int
                            > (r #>> '{denominators,V,n}')::int)))

        AND NOT EXISTS (
            SELECT 1 FROM jsonb_array_elements(
                NEW.projection -> 'rows') r
            WHERE r <> '{"state":"withheld"}'::jsonb
              AND (false
                   OR (r #>> '{metrics,pair_coverage_pct,state}' = 'available'
                       AND abs(CASE WHEN position('/' in
                                    r #>> '{metrics,pair_coverage_pct,exact}') > 0
                                THEN split_part(r #>>
                                        '{metrics,pair_coverage_pct,exact}',
                                        '/',1)::numeric
                                     / split_part(r #>>
                                        '{metrics,pair_coverage_pct,exact}',
                                        '/',2)::numeric
                                ELSE (r #>>
                                        '{metrics,pair_coverage_pct,exact}')::numeric
                           END
                           - 100.0 * (r #>>
                                '{denominators,K,n}')::numeric
                             / (r #>>
                                '{denominators,E,n}')::numeric)
                           > 0.005)
                   OR (r #>> '{metrics,evidence_coverage_pct,state}' = 'available'
                       AND abs(CASE WHEN position('/' in
                                    r #>> '{metrics,evidence_coverage_pct,exact}') > 0
                                THEN split_part(r #>>
                                        '{metrics,evidence_coverage_pct,exact}',
                                        '/',1)::numeric
                                     / split_part(r #>>
                                        '{metrics,evidence_coverage_pct,exact}',
                                        '/',2)::numeric
                                ELSE (r #>>
                                        '{metrics,evidence_coverage_pct,exact}')::numeric
                           END
                           - 100.0 * (r #>>
                                '{denominators,V,n}')::numeric
                             / (r #>>
                                '{denominators,E,n}')::numeric)
                           > 0.005)
                   OR (r #>> '{metrics,attainment_pct,state}' = 'available'
                       AND abs(CASE WHEN position('/' in
                                    r #>> '{metrics,attainment_pct,exact}') > 0
                                THEN split_part(r #>>
                                        '{metrics,attainment_pct,exact}',
                                        '/',1)::numeric
                                     / split_part(r #>>
                                        '{metrics,attainment_pct,exact}',
                                        '/',2)::numeric
                                ELSE (r #>>
                                        '{metrics,attainment_pct,exact}')::numeric
                           END
                           - 100.0 * (r #>>
                                '{denominators,A,n}')::numeric
                             / (r #>>
                                '{denominators,V,n}')::numeric)
                           > 0.005)
                   OR EXISTS (
                        SELECT 1 FROM jsonb_each(r -> 'metrics') mm
                        WHERE mm.key <> 'missing_or_insufficient'
                          AND mm.value ->> 'state' = 'available'
                          AND mm.value ->> 'display_text' NOT IN (
                                (mm.value ->> 'display') || '%',
                                translate(mm.value ->> 'display',
                                    '0123456789.',
                                    '٠١٢٣٤٥٦٧٨٩٫') || '٪'))))

    )) THEN
        RAISE EXCEPTION 'closed report projection required'
            USING ERRCODE = '42501';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER report_snapshot_guard
    BEFORE INSERT ON gov.report_snapshot
    FOR EACH ROW EXECUTE FUNCTION gov.guard_report_snapshot();
CREATE FUNCTION gov.guard_released_cell()
RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
SET search_path = gov, pg_temp AS $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM gov.report_snapshot r
        WHERE r.tenant_id = NEW.tenant_id AND r.id = NEW.report_id
          AND r.cohort_id = NEW.cohort_id
          AND r.state <> 'withheld'
          AND r.history_epoch = NEW.history_epoch
          AND r.projection_digest = NEW.projection_digest)
       OR NEW.semantic_cell <> 'report-projection' THEN
        RAISE EXCEPTION 'ledger requires released snapshot'
            USING ERRCODE = '42501';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER released_cell_guard
    BEFORE INSERT ON gov.released_cell_ledger
    FOR EACH ROW EXECUTE FUNCTION gov.guard_released_cell();
GRANT USAGE ON SCHEMA gov TO qisha_app;
GRANT SELECT, INSERT ON gov.report_snapshot TO qisha_app;
GRANT SELECT, INSERT ON gov.released_cell_ledger TO qisha_app;
RESET ROLE;
