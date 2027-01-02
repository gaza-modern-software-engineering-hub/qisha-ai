-- PR50 slices 1-2: rubric and occurrence definitions, evaluator, synthetic and activation gates.
-- Disposable profile only. Requires 007 (authority, definitions), 012, 013 and 030; independent of 050.
DO $$ BEGIN IF current_setting('cluster_name',true) IS DISTINCT FROM 'qisha_f05_03_disposable' THEN RAISE EXCEPTION 'disposable cluster required'; END IF; END $$;
CREATE SCHEMA competency AUTHORIZATION qisha_f05_03_owner;
SET ROLE qisha_f05_03_owner;

-- Declarative rubric validation. Mirrors qisha/modules/m04/rubric.py; no expression is evaluated.
CREATE FUNCTION competency.require(ok boolean) RETURNS void
LANGUAGE plpgsql IMMUTABLE SET search_path = pg_catalog AS $$
BEGIN
    IF ok IS NOT TRUE THEN
        RAISE EXCEPTION 'Invalid competency configuration' USING ERRCODE = '23514';
    END IF;
END;
$$;

CREATE FUNCTION competency.has_keys(value jsonb, required text[], optional text[] DEFAULT '{}') RETURNS boolean
LANGUAGE sql IMMUTABLE SET search_path = pg_catalog AS $$
    SELECT CASE WHEN jsonb_typeof(value) = 'object'
        THEN value ?& required AND value - (required || optional) = '{}'::jsonb ELSE false END;
$$;

CREATE FUNCTION competency.decimal_value(value jsonb) RETURNS numeric
LANGUAGE plpgsql IMMUTABLE SET search_path = pg_catalog AS $$
DECLARE raw text := value #>> '{}';
BEGIN
    PERFORM competency.require(jsonb_typeof(value) = 'string'
        AND raw ~ '^-?(0|[1-9][0-9]{0,6})([.][0-9]{1,4})?$');
    PERFORM competency.require(abs(raw::numeric) <= 1000000);
    RETURN raw::numeric;
END;
$$;

CREATE FUNCTION competency.check_text(value jsonb) RETURNS void
LANGUAGE sql IMMUTABLE SET search_path = pg_catalog AS $$
    SELECT competency.require(jsonb_typeof(value) = 'string' AND value #>> '{}' ~ '[^[:space:]]'
        AND value #>> '{}' !~ '[[:cntrl:]]' AND char_length(value #>> '{}') <= 200);
$$;

CREATE FUNCTION competency.permitted(scale jsonb, candidate jsonb) RETURNS boolean
LANGUAGE plpgsql IMMUTABLE SET search_path = pg_catalog AS $$
DECLARE number numeric;
BEGIN
    IF jsonb_typeof(candidate) IS DISTINCT FROM 'string' THEN RETURN false; END IF;
    IF scale->>'type' = 'numeric' THEN
        IF (candidate #>> '{}') !~ '^-?(0|[1-9][0-9]{0,6})([.][0-9]{1,4})?$' THEN RETURN false; END IF;
        number := (candidate #>> '{}')::numeric;
        RETURN number BETWEEN (scale->>'min')::numeric AND (scale->>'max')::numeric
            AND mod(number - (scale->>'min')::numeric, (scale->>'step')::numeric) = 0;
    END IF;
    RETURN EXISTS (SELECT 1 FROM jsonb_array_elements(scale->'levels') l WHERE l->>'code' = candidate #>> '{}');
END;
$$;

CREATE FUNCTION competency.check_rubric(rubric jsonb) RETURNS void
LANGUAGE plpgsql IMMUTABLE SET search_path = pg_catalog AS $$
DECLARE
    id_pattern constant text := '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$';
    code_pattern constant text := '^[A-Za-z0-9][A-Za-z0-9_.-]{0,59}$';
    scales jsonb := '{}';
    types text[] := '{}';
    used text[] := '{}';
    seen text[] := '{}';
    members text[] := '{}';
    member_scales text[] := '{}';
    item jsonb;
    level jsonb;
    scale jsonb;
    rule jsonb;
    kind text;
    method text;
    previous numeric;
    total numeric := 0;
    low numeric;
    high numeric;
    step numeric;
    required integer;
    mandatory boolean := false;
BEGIN
    PERFORM competency.require(competency.has_keys(rubric, ARRAY['schema','provenance','title_en','title_ar',
        'skill_version_id','instrument_version_id','scales','indicators','aggregate','assessors','agreement',
        'resolution']));
    PERFORM competency.require(rubric->'schema' = '"qisha.rubric/1"'::jsonb
        AND rubric->'provenance' IN ('"synthetic"'::jsonb, '"institutional"'::jsonb)
        AND (rubric->>'skill_version_id') ~ id_pattern AND (rubric->>'instrument_version_id') ~ id_pattern);
    PERFORM competency.check_text(rubric->'title_en');
    PERFORM competency.check_text(rubric->'title_ar');

    PERFORM competency.require(jsonb_typeof(rubric->'scales') = 'array'
        AND jsonb_typeof(rubric->'indicators') = 'array');
    PERFORM competency.require(jsonb_array_length(rubric->'scales') BETWEEN 1 AND 20
        AND jsonb_array_length(rubric->'indicators') BETWEEN 1 AND 100);
    FOR item IN SELECT value FROM jsonb_array_elements(rubric->'scales') LOOP
        kind := item->>'type';
        PERFORM competency.require(jsonb_typeof(item->'code') = 'string' AND item->>'code' ~ code_pattern
            AND NOT scales ? (item->>'code'));
        IF kind = 'numeric' THEN
            PERFORM competency.require(competency.has_keys(item, ARRAY['code','type','min','max','step']));
            low := competency.decimal_value(item->'min');
            high := competency.decimal_value(item->'max');
            step := competency.decimal_value(item->'step');
            PERFORM competency.require(low < high AND step > 0);
            PERFORM competency.require(mod(high - low, step) = 0 AND (high - low) / step <= 10000);
        ELSE
            PERFORM competency.require(kind IN ('ordinal','categorical','binary')
                AND competency.has_keys(item, ARRAY['code','type','levels'])
                AND jsonb_typeof(item->'levels') = 'array');
            PERFORM competency.require(jsonb_array_length(item->'levels')
                BETWEEN 2 AND (CASE WHEN kind = 'binary' THEN 2 ELSE 20 END));
            previous := -1;
            FOR level IN SELECT value FROM jsonb_array_elements(item->'levels') LOOP
                PERFORM competency.require(competency.has_keys(level, ARRAY['code','label_en','label_ar'])
                    AND jsonb_typeof(level->'code') = 'number' AND (level->>'code') ~ '^(0|[1-9][0-9]{0,2})$');
                PERFORM competency.require((level->>'code')::numeric > previous);
                previous := (level->>'code')::numeric;
                PERFORM competency.check_text(level->'label_en');
                PERFORM competency.check_text(level->'label_ar');
            END LOOP;
        END IF;
        scales := scales || jsonb_build_object(item->>'code', item);
    END LOOP;

    method := rubric->'aggregate'->>'method';
    IF method = 'none' THEN
        PERFORM competency.require(competency.has_keys(rubric->'aggregate', ARRAY['method']));
    ELSE
        PERFORM competency.require(method IN ('weighted','unweighted')
            AND competency.has_keys(rubric->'aggregate', ARRAY['method','indicators','threshold_percent'])
            AND jsonb_typeof(rubric->'aggregate'->'indicators') = 'array');
        PERFORM competency.require(jsonb_array_length(rubric->'aggregate'->'indicators') BETWEEN 1 AND 100
            AND competency.decimal_value(rubric->'aggregate'->'threshold_percent') > 0
            AND competency.decimal_value(rubric->'aggregate'->'threshold_percent') <= 100);
        SELECT array_agg(value) INTO members FROM jsonb_array_elements_text(rubric->'aggregate'->'indicators');
        PERFORM competency.require((SELECT count(DISTINCT m) FROM unnest(members) m) = cardinality(members));
    END IF;

    FOR item IN SELECT value FROM jsonb_array_elements(rubric->'indicators') LOOP
        PERFORM competency.require(competency.has_keys(item,
            ARRAY['code','label_en','label_ar','scale','mandatory','evidence_required'], ARRAY['pass','weight']));
        PERFORM competency.require(jsonb_typeof(item->'code') = 'string' AND item->>'code' ~ code_pattern
            AND NOT (item->>'code') = ANY (seen) AND jsonb_typeof(item->'scale') = 'string'
            AND scales ? (item->>'scale') AND jsonb_typeof(item->'mandatory') = 'boolean'
            AND jsonb_typeof(item->'evidence_required') = 'boolean'
            AND (item->'mandatory')::boolean = (item ? 'pass'));
        seen := seen || (item->>'code');
        PERFORM competency.check_text(item->'label_en');
        PERFORM competency.check_text(item->'label_ar');
        scale := scales->(item->>'scale');
        kind := scale->>'type';
        used := used || (item->>'scale');
        types := types || kind;
        IF (item->'mandatory')::boolean THEN
            mandatory := true;
            rule := item->'pass';
            PERFORM competency.require((item->'evidence_required')::boolean);
            IF competency.has_keys(rule, ARRAY['at_least']) THEN
                -- at_least must exclude the lowest permitted value, or it decides nothing.
                PERFORM competency.require(kind IN ('numeric','ordinal')
                    AND competency.permitted(scale, rule->'at_least'));
                PERFORM competency.require((rule->>'at_least')::numeric > CASE WHEN kind = 'numeric'
                    THEN (scale->>'min')::numeric ELSE (scale->'levels'->0->>'code')::numeric END);
            ELSE
                PERFORM competency.require(kind <> 'numeric' AND competency.has_keys(rule, ARRAY['one_of'])
                    AND jsonb_typeof(rule->'one_of') = 'array');
                PERFORM competency.require(jsonb_array_length(rule->'one_of') > 0
                    AND jsonb_array_length(rule->'one_of') < jsonb_array_length(scale->'levels')
                    AND (SELECT bool_and(competency.permitted(scale, value))
                         FROM jsonb_array_elements(rule->'one_of'))
                    AND (SELECT count(DISTINCT value) FROM jsonb_array_elements(rule->'one_of'))
                        = jsonb_array_length(rule->'one_of'));
            END IF;
        END IF;
        IF (item->>'code') = ANY (members) THEN
            PERFORM competency.require(kind = 'numeric' AND (item->'evidence_required')::boolean);
            member_scales := member_scales || (item->>'scale');
        END IF;
        IF method = 'weighted' AND (item->>'code') = ANY (members) THEN
            PERFORM competency.require(item ? 'weight');
            PERFORM competency.require(competency.decimal_value(item->'weight') > 0);
            total := total + competency.decimal_value(item->'weight');
        ELSE
            PERFORM competency.require(NOT item ? 'weight');
        END IF;
    END LOOP;
    PERFORM competency.require((SELECT bool_and(k = ANY (used)) FROM jsonb_object_keys(scales) k));
    PERFORM competency.require(members <@ seen AND (SELECT count(DISTINCT s) FROM unnest(member_scales) s) <= 1);
    PERFORM competency.require(method <> 'weighted' OR total = 100);
    PERFORM competency.require(mandatory OR method <> 'none');

    PERFORM competency.require(competency.has_keys(rubric->'assessors', ARRAY['required','exclude_cohort_trainer'])
        AND jsonb_typeof(rubric->'assessors'->'required') = 'number'
        AND (rubric->'assessors'->>'required') ~ '^[1-5]$'
        AND jsonb_typeof(rubric->'assessors'->'exclude_cohort_trainer') = 'boolean');
    required := (rubric->'assessors'->>'required')::integer;
    -- A sole assessor may not be the cohort trainer (SOD-05, SOD-11).
    PERFORM competency.require(required > 1 OR (rubric->'assessors'->>'exclude_cohort_trainer')::boolean);
    IF required = 1 THEN
        PERFORM competency.require(rubric->'agreement' = '{"method":"single_rating"}'::jsonb);
    ELSE
        SELECT array_agg(DISTINCT t) INTO types FROM unnest(types) t;
        PERFORM competency.require(competency.has_keys(rubric->'agreement', ARRAY['method'] || types)
            AND rubric->'agreement'->>'method' = 'per_scale');
        FOREACH kind IN ARRAY types LOOP
            rule := rubric->'agreement'->kind;
            IF kind = 'numeric' THEN
                low := competency.decimal_value(rule);
                PERFORM competency.require(low >= 0 AND (SELECT bool_and(low < (v->>'max')::numeric - (v->>'min')::numeric)
                    FROM jsonb_each(scales) e(k, v) WHERE v->>'type' = 'numeric'));
            ELSIF kind = 'ordinal' THEN
                PERFORM competency.require(jsonb_typeof(rule) = 'number' AND (rule #>> '{}') ~ '^(0|[1-9][0-9]?)$');
                PERFORM competency.require((SELECT bool_and((rule #>> '{}')::integer < jsonb_array_length(v->'levels') - 1)
                    FROM jsonb_each(scales) e(k, v) WHERE v->>'type' = 'ordinal'));
            ELSE
                PERFORM competency.require(rule = '"exact"'::jsonb);
            END IF;
        END LOOP;
    END IF;
    PERFORM competency.require(rubric->'resolution' = '{"method":"none"}'::jsonb
        OR (required >= 2 AND rubric->'resolution' = '{"method":"additional_assessor"}'::jsonb));
END;
$$;

-- One assessor's result: every mandatory pass AND the exact aggregate against the threshold.
CREATE FUNCTION competency.assessor_result(rubric jsonb, ratings jsonb) RETURNS jsonb
LANGUAGE plpgsql IMMUTABLE SET search_path = pg_catalog AS $$
DECLARE
    item jsonb;
    scale jsonb;
    value text;
    weight numeric;
    numerator numeric := 0;
    denominator numeric := 0;
    failed text[] := '{}';
BEGIN
    FOR item IN SELECT i FROM jsonb_array_elements(rubric->'indicators') i LOOP
        SELECT s INTO scale FROM jsonb_array_elements(rubric->'scales') s WHERE s->>'code' = item->>'scale';
        value := ratings->>(item->>'code');
        IF item ? 'pass' AND NOT (CASE WHEN item->'pass' ? 'at_least'
                THEN value::numeric >= (item->'pass'->>'at_least')::numeric
                ELSE item->'pass'->'one_of' ? value END) THEN
            failed := failed || 'mandatory_not_met'::text;
        END IF;
        IF rubric->'aggregate'->'indicators' ? (item->>'code') THEN
            weight := CASE WHEN rubric->'aggregate'->>'method' = 'weighted'
                THEN (item->>'weight')::numeric ELSE 1 END;
            numerator := numerator + 100 * weight * (value::numeric - (scale->>'min')::numeric);
            denominator := denominator + weight * ((scale->>'max')::numeric - (scale->>'min')::numeric);
        END IF;
    END LOOP;
    IF denominator > 0 AND numerator < (rubric->'aggregate'->>'threshold_percent')::numeric * denominator THEN
        failed := failed || 'threshold_not_met'::text;
    END IF;
    RETURN jsonb_build_object(
        'met', cardinality(failed) = 0,
        'failed', to_jsonb(ARRAY(SELECT DISTINCT f FROM unnest(failed) f ORDER BY f)),
        'percent', CASE WHEN denominator > 0
            THEN trim_scale(numerator)::text || '/' || trim_scale(denominator)::text END);
END;
$$;

CREATE FUNCTION competency.outcome(
    result text, reasons jsonb, assessors jsonb DEFAULT '[]', disputed jsonb DEFAULT '[]', advisory jsonb DEFAULT '[]'
) RETURNS jsonb LANGUAGE sql IMMUTABLE SET search_path = pg_catalog AS $$
    SELECT jsonb_build_object('evaluator', 'competency.evaluate_v1', 'result', result, 'reasons', reasons,
        -- Four distinct findings: missing, invalid, demonstrated failure, unresolved disagreement.
        'state', CASE
            WHEN result = 'eligible_met' THEN 'met'
            WHEN result = 'eligible_not_met' THEN 'demonstrated_failure'
            WHEN reasons ?| ARRAY['missing_evidence', 'insufficient_assessors'] THEN 'missing_evidence'
            WHEN reasons ? 'invalid_configuration' THEN 'invalid_configuration'
            WHEN reasons ? 'invalid_evidence' THEN 'invalid_evidence'
            ELSE 'unresolved_disagreement' END,
        'assessors', assessors, 'disputed', disputed, 'advisory', advisory);
$$;

-- The single implementation of the decision rule. A behaviour change adds evaluate_v2.
-- ratings: [{"assessor": text, "additional": bool, "values": {indicator: "value"}}]
CREATE FUNCTION competency.evaluate_v1(rubric jsonb, ratings jsonb) RETURNS jsonb
LANGUAGE plpgsql IMMUTABLE SET search_path = pg_catalog AS $$
DECLARE
    rating jsonb;
    item jsonb;
    scale jsonb;
    third jsonb;
    primaries jsonb := '[]';
    results jsonb := '[]';
    resolved jsonb := '{}';
    decided jsonb := '[]';
    everyone jsonb;
    winner jsonb;
    disputed text[] := '{}';
    advisory text[] := '{}';
    required integer;
    code text;
    kind text;
    present integer;
    spread numeric;
    beyond boolean;
    split boolean;
    missing boolean := false;
    met integer := 0;
    votes integer := 0;
    reasons jsonb;
BEGIN
    BEGIN
        PERFORM competency.check_rubric(rubric);
    EXCEPTION WHEN OTHERS THEN
        RETURN competency.outcome('blocked', '["invalid_configuration"]');
    END;
    required := (rubric->'assessors'->>'required')::integer;

    IF jsonb_typeof(ratings) IS DISTINCT FROM 'array' THEN
        RETURN competency.outcome('blocked', '["invalid_evidence"]');
    END IF;
    FOR rating IN SELECT value FROM jsonb_array_elements(ratings) LOOP
        IF NOT competency.has_keys(rating, ARRAY['assessor','additional','values'])
           OR jsonb_typeof(rating->'assessor') <> 'string' OR jsonb_typeof(rating->'additional') <> 'boolean'
           OR jsonb_typeof(rating->'values') <> 'object' THEN
            RETURN competency.outcome('blocked', '["invalid_evidence"]');
        END IF;
        FOR code IN SELECT jsonb_object_keys(rating->'values') LOOP
            SELECT s INTO scale FROM jsonb_array_elements(rubric->'indicators') i
                JOIN jsonb_array_elements(rubric->'scales') s ON s->>'code' = i->>'scale'
                WHERE i->>'code' = code;
            IF NOT FOUND OR NOT competency.permitted(scale, rating->'values'->code) THEN
                RETURN competency.outcome('blocked', '["invalid_evidence"]');
            END IF;
        END LOOP;
        IF (rating->'additional')::boolean THEN
            IF third IS NOT NULL THEN RETURN competency.outcome('blocked', '["invalid_evidence"]'); END IF;
            third := rating;
        ELSE
            primaries := primaries || jsonb_build_array(rating);
        END IF;
    END LOOP;
    IF jsonb_array_length(primaries) > required
       OR (SELECT count(DISTINCT r->>'assessor') FROM jsonb_array_elements(ratings) r) <> jsonb_array_length(ratings) THEN
        RETURN competency.outcome('blocked', '["invalid_evidence"]');
    END IF;
    IF jsonb_array_length(primaries) < required THEN
        RETURN competency.outcome('blocked', '["insufficient_assessors"]');
    END IF;

    -- A required value is evidence-required, mandatory or aggregated; the rubric makes the last two the former.
    SELECT EXISTS (
        SELECT 1 FROM jsonb_array_elements(rubric->'indicators') i, jsonb_array_elements(primaries) r
        WHERE (i->'evidence_required')::boolean AND NOT r->'values' ? (i->>'code')
    ) INTO missing;
    IF missing THEN RETURN competency.outcome('blocked', '["missing_evidence"]'); END IF;

    FOR rating IN SELECT value FROM jsonb_array_elements(primaries) LOOP
        results := results || jsonb_build_array(competency.assessor_result(rubric, rating->'values')
            || jsonb_build_object('assessor', rating->'assessor', 'additional', false));
    END LOOP;
    SELECT count(DISTINCT r->'met') > 1 INTO split FROM jsonb_array_elements(results) r;

    FOR item IN SELECT value FROM jsonb_array_elements(rubric->'indicators') LOOP
        code := item->>'code';
        SELECT s INTO scale FROM jsonb_array_elements(rubric->'scales') s WHERE s->>'code' = item->>'scale';
        kind := scale->>'type';
        SELECT count(*) INTO present FROM jsonb_array_elements(primaries) r WHERE r->'values' ? code;
        IF present = 0 OR required = 1 THEN CONTINUE; END IF;
        IF kind = 'numeric' THEN
            SELECT max((r->'values'->>code)::numeric) - min((r->'values'->>code)::numeric) INTO spread
                FROM jsonb_array_elements(primaries) r;
            beyond := spread > (rubric->'agreement'->>'numeric')::numeric;
        ELSIF kind = 'ordinal' THEN
            SELECT max(l.ordinal) - min(l.ordinal) INTO spread
                FROM jsonb_array_elements(primaries) r
                JOIN jsonb_array_elements(scale->'levels') WITH ORDINALITY l(entry, ordinal)
                    ON l.entry->>'code' = r->'values'->>code;
            beyond := spread > (rubric->'agreement'->>'ordinal')::numeric;
        ELSE
            SELECT count(DISTINCT r->'values'->>code) > 1 INTO beyond FROM jsonb_array_elements(primaries) r;
        END IF;
        beyond := beyond OR present < required;
        IF item ? 'pass' THEN
            SELECT beyond OR count(DISTINCT CASE WHEN item->'pass' ? 'at_least'
                    THEN (r->'values'->>code)::numeric >= (item->'pass'->>'at_least')::numeric
                    ELSE item->'pass'->'one_of' ? (r->'values'->>code) END) > 1
                INTO beyond FROM jsonb_array_elements(primaries) r;
        END IF;
        IF beyond THEN
            IF (item->'mandatory')::boolean OR coalesce(rubric->'aggregate'->'indicators' ? code, false) THEN
                disputed := disputed || code;
            ELSE
                advisory := advisory || code;
            END IF;
        END IF;
    END LOOP;

    IF cardinality(disputed) = 0 AND NOT split THEN
        SELECT coalesce(jsonb_agg(DISTINCT f ORDER BY f), '[]') INTO reasons
            FROM jsonb_array_elements(results) r, jsonb_array_elements(r->'failed') f;
        RETURN competency.outcome(
            CASE WHEN (results->0->'met')::boolean THEN 'eligible_met' ELSE 'eligible_not_met' END,
            reasons, results, '[]', to_jsonb(advisory));
    END IF;

    -- Explicit resolution only: the designated additional rating. Nothing is averaged.
    IF rubric->'resolution'->>'method' <> 'additional_assessor' OR third IS NULL
       OR EXISTS (SELECT 1 FROM jsonb_array_elements(rubric->'indicators') i
                  WHERE (i->'evidence_required')::boolean AND NOT third->'values' ? (i->>'code'))
       -- It may not contradict a mandatory pass both originals agree on.
       OR EXISTS (SELECT 1 FROM jsonb_array_elements(rubric->'indicators') i
                  WHERE i ? 'pass' AND NOT (i->>'code') = ANY (disputed)
                    AND (CASE WHEN i->'pass' ? 'at_least'
                           THEN (third->'values'->>(i->>'code'))::numeric >= (i->'pass'->>'at_least')::numeric
                           ELSE i->'pass'->'one_of' ? (third->'values'->>(i->>'code')) END)
                        IS DISTINCT FROM (CASE WHEN i->'pass' ? 'at_least'
                           THEN (primaries->0->'values'->>(i->>'code'))::numeric >= (i->'pass'->>'at_least')::numeric
                           ELSE i->'pass'->'one_of' ? (primaries->0->'values'->>(i->>'code')) END)) THEN
        RETURN competency.outcome('blocked', '["unresolved_disagreement"]', results,
            to_jsonb(disputed), to_jsonb(advisory));
    END IF;

    -- Each disputed indicator takes the value that more than half of all ratings hold, originals and
    -- additional together; a tie or a plurality stays open. No stored rating changes.
    everyone := primaries || jsonb_build_array(third);
    FOREACH code IN ARRAY disputed LOOP
        SELECT c->>'type' INTO kind FROM jsonb_array_elements(rubric->'indicators') i
            JOIN jsonb_array_elements(rubric->'scales') c ON c->>'code' = i->>'scale'
            WHERE i->>'code' = code;
        SELECT (array_agg(r.value->'values'->code ORDER BY r.n))[1] INTO winner
            FROM jsonb_array_elements(everyone) WITH ORDINALITY r(value, n)
            GROUP BY CASE WHEN kind = 'numeric'
                THEN trim_scale((r.value->'values'->>code)::numeric)::text ELSE r.value->'values'->>code END
            HAVING count(*) * 2 > jsonb_array_length(everyone);
        IF NOT FOUND THEN
            RETURN competency.outcome('blocked', '["unresolved_disagreement"]', results,
                to_jsonb(disputed), to_jsonb(advisory));
        END IF;
        resolved := resolved || jsonb_build_object(code, winner);
    END LOOP;

    -- 'assessors' reports what each assessor rated; 'decided' applies the resolved values.
    results := results || jsonb_build_array(competency.assessor_result(rubric, third->'values')
        || jsonb_build_object('assessor', third->'assessor', 'additional', true));
    FOR rating IN SELECT value FROM jsonb_array_elements(everyone) LOOP
        decided := decided || jsonb_build_array(competency.assessor_result(rubric, (rating->'values') || resolved)
            || jsonb_build_object('additional', rating->'additional'));
    END LOOP;
    -- If the resolved originals agree that is the result, otherwise the majority including the
    -- additional assessor. A tie stays unresolved.
    SELECT count(*) FILTER (WHERE (r->'met')::boolean), count(*) INTO met, votes
        FROM jsonb_array_elements(decided) r;
    IF (SELECT count(DISTINCT r->'met') FROM jsonb_array_elements(decided) r
            WHERE NOT (r->'additional')::boolean) = 1 THEN
        split := (decided->0->'met')::boolean;
    ELSIF met * 2 = votes THEN
        RETURN competency.outcome('blocked', '["unresolved_disagreement"]', results,
            to_jsonb(disputed), to_jsonb(advisory));
    ELSE
        split := met * 2 > votes;
    END IF;
    SELECT coalesce(jsonb_agg(DISTINCT f ORDER BY f), '[]') INTO reasons
        FROM jsonb_array_elements(decided) r, jsonb_array_elements(r->'failed') f
        WHERE NOT split;
    RETURN competency.outcome(CASE WHEN split THEN 'eligible_met' ELSE 'eligible_not_met' END,
        reasons, results, to_jsonb(disputed), to_jsonb(advisory))
        || jsonb_build_object('resolved', resolved);
END;
$$;

CREATE FUNCTION competency.check_occurrence(content jsonb) RETURNS void
LANGUAGE plpgsql IMMUTABLE SET search_path = pg_catalog AS $$
DECLARE
    id_pattern constant text := '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$';
    time_pattern constant text := '^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$';
BEGIN
    PERFORM competency.require(competency.has_keys(content,
        ARRAY['instrument_version_id','rubric_version_id','occasion','opens_at','closes_at'],
        ARRAY['additional_assessor_id']));
    PERFORM competency.require((content->>'instrument_version_id') ~ id_pattern
        AND (content->>'rubric_version_id') ~ id_pattern
        AND (NOT content ? 'additional_assessor_id' OR (content->>'additional_assessor_id') ~ id_pattern)
        AND jsonb_typeof(content->'occasion') = 'string'
        AND content->>'occasion' ~ '^[A-Za-z0-9][A-Za-z0-9_.-]{0,59}$'
        AND content->>'opens_at' ~ time_pattern AND content->>'closes_at' ~ time_pattern);
    BEGIN
        PERFORM competency.require((content->>'opens_at')::timestamptz < (content->>'closes_at')::timestamptz);
    EXCEPTION WHEN data_exception THEN
        PERFORM competency.require(false);
    END;
END;
$$;

-- New M04 definition kinds. Earlier bodies are wrapped, not copied.
ALTER TABLE defs.skill_version DROP CONSTRAINT skill_version_kind_check,
    ADD CONSTRAINT skill_version_kind_check CHECK (kind IN ('skills', 'instruments', 'skill-maps', 'targets',
        'attempt-policies', 'rubrics', 'assessment-occurrences')),
    -- Rubrics and occurrences are program or cohort scoped; no group review purpose exists for them.
    ADD CONSTRAINT competency_scope_check CHECK (kind NOT IN ('rubrics', 'assessment-occurrences') OR group_id IS NULL),
    -- One approved rubric per evidence pair and scope: no choosing a rubric after seeing ratings.
    ADD CONSTRAINT approved_rubric_scope EXCLUDE USING gist (
        tenant_id WITH =, program_id WITH =,
        (coalesce(cohort_id, '00000000-0000-0000-0000-000000000000'::uuid)) WITH =,
        ((content->>'skill_version_id')::uuid) WITH =,
        ((content->>'instrument_version_id')::uuid) WITH =
    ) WHERE (kind = 'rubrics' AND status = 'approved');
ALTER TABLE defs.definition_approval DROP CONSTRAINT definition_approval_artifact_type_check,
    ADD CONSTRAINT definition_approval_artifact_type_check CHECK (artifact_type IN ('skills', 'instruments',
        'skill-maps', 'targets', 'attempt-policies', 'rubrics', 'assessment-occurrences'));
ALTER TABLE defs.definition_reason_code
    DROP CONSTRAINT definition_reason_code_kind_check,
    DROP CONSTRAINT definition_reason_code_catalogue_version_check,
    ADD CONSTRAINT definition_reason_code_kind_check CHECK (kind IN ('skills', 'instruments', 'skill-maps',
        'targets', 'attempt-policies', 'rubrics', 'assessment-occurrences')),
    ADD CONSTRAINT definition_reason_code_catalogue_version_check
        CHECK (catalogue_version IN ('1.0.0', '1.1.0', '1.2.0'));
INSERT INTO defs.definition_reason_code (
    catalogue_id, catalogue_version, kind, status, code, label_en, label_ar, decision_reference, active
)
SELECT 'm15.skill_definition_decision', '1.2.0', kind, status, code, label_en, label_ar,
       'PR50-controlled-amendment-A7', true
FROM (SELECT DISTINCT status, code, label_en, label_ar FROM defs.definition_reason_code
      WHERE kind = 'targets') AS generic
CROSS JOIN unnest(ARRAY['rubrics', 'assessment-occurrences']) AS names(kind);

ALTER FUNCTION defs.checked_definition_content(text, text) RENAME TO checked_definition_content_before_053;
CREATE FUNCTION defs.checked_definition_content(p_kind text, p_canonical text) RETURNS jsonb
LANGUAGE plpgsql IMMUTABLE SET search_path = pg_catalog AS $$
DECLARE content jsonb;
BEGIN
    IF p_kind NOT IN ('rubrics', 'assessment-occurrences') THEN
        RETURN defs.checked_definition_content_before_053(p_kind, p_canonical);
    END IF;
    content := p_canonical::jsonb;
    PERFORM competency.require(octet_length(p_canonical) <= 131072);
    IF p_kind = 'rubrics' THEN
        PERFORM competency.check_rubric(content);
    ELSE
        PERFORM competency.check_occurrence(content);
    END IF;
    RETURN content;
END;
$$;

ALTER FUNCTION defs.batch2_links_current(defs.skill_version) RENAME TO batch2_links_current_before_053;
CREATE FUNCTION defs.batch2_links_current(row_to_check defs.skill_version) RETURNS boolean
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
DECLARE instrument defs.skill_version;
DECLARE linked defs.skill_version;
BEGIN
    IF row_to_check.kind NOT IN ('rubrics', 'assessment-occurrences') THEN
        RETURN defs.batch2_links_current_before_053(row_to_check);
    END IF;
    SELECT * INTO instrument FROM defs.skill_version AS s
    WHERE (s.tenant_id, s.program_id, s.id, s.kind, s.status) = (row_to_check.tenant_id, row_to_check.program_id,
            (row_to_check.content->>'instrument_version_id')::uuid, 'instruments', 'approved')
      AND (s.cohort_id, s.group_id) IS NOT DISTINCT FROM (row_to_check.cohort_id, row_to_check.group_id)
      AND s.content_sha256 = encode(sha256(convert_to(s.content_canonical, 'UTF8')), 'hex');
    IF NOT FOUND OR instrument.content->>'measurement_type' <> 'observed_performance' THEN RETURN false; END IF;
    SELECT * INTO linked FROM defs.skill_version AS s
    WHERE (s.tenant_id, s.program_id, s.status) = (row_to_check.tenant_id, row_to_check.program_id, 'approved')
      AND (s.kind, s.id) = (CASE WHEN row_to_check.kind = 'rubrics' THEN 'skills' ELSE 'rubrics' END,
            (row_to_check.content->>(CASE WHEN row_to_check.kind = 'rubrics'
                THEN 'skill_version_id' ELSE 'rubric_version_id' END))::uuid)
      AND (s.cohort_id, s.group_id) IS NOT DISTINCT FROM (row_to_check.cohort_id, row_to_check.group_id)
      AND s.content_sha256 = encode(sha256(convert_to(s.content_canonical, 'UTF8')), 'hex');
    IF NOT FOUND THEN RETURN false; END IF;
    IF row_to_check.kind = 'rubrics' THEN
        RETURN (row_to_check.code LIKE 'SYN-%') = (row_to_check.content->>'provenance' = 'synthetic');
    END IF;
    RETURN linked.content->>'instrument_version_id' = row_to_check.content->>'instrument_version_id';
END;
$$;

-- Occurrences follow the attempt-policy author (MEOfficer, duty 'me') and resource R08.
CREATE OR REPLACE FUNCTION defs.require_skill_authority(
    p_session_proof text, p_csrf_proof text, p_program_id uuid, p_cohort_id uuid,
    p_group_id uuid, p_approve boolean, p_drafter uuid DEFAULT NULL, p_kind text DEFAULT 'skills', p_operation text DEFAULT NULL
) RETURNS TABLE (tenant_id uuid, user_id uuid, auth_epoch bigint, active_role text, grant_ref uuid)
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
DECLARE actor record;
DECLARE group_ref uuid;
DECLARE review_purpose text := CASE WHEN p_approve THEN defs.review_purpose(p_kind,p_operation,p_group_id) END;
DECLARE me_drafted boolean := p_kind IN ('attempt-policies', 'assessment-occurrences');
BEGIN
    -- The canonical session lock shares the authority fence with revocation.
    SELECT * INTO actor FROM app.lock_int001_session(p_session_proof);
    IF NOT FOUND
        OR app.int001_csrf_valid(p_session_proof, p_csrf_proof) IS NOT TRUE
        OR (p_approve AND p_kind = 'attempt-policies' AND review_purpose IS NULL)
        OR actor.active_role <> (CASE WHEN p_approve THEN 'ExpertApprover'
            WHEN me_drafted THEN 'MEOfficer' ELSE 'Trainer' END)
        OR (p_approve AND actor.fresh_step_up IS NOT TRUE)
        OR NOT EXISTS (
            SELECT 1 FROM int001_private.session_scope(
                actor.tenant_id, actor.session_id, p_program_id, p_cohort_id, p_group_id
            )
        )
        OR (review_purpose IS NULL AND NOT EXISTS (
            SELECT 1 FROM app.int001_staff_assignments(p_session_proof) AS staff
            WHERE (staff.tenant_id, staff.user_id, staff.program_id)
                    = (actor.tenant_id, actor.user_id, p_program_id)
              AND staff.cohort_id IS NOT DISTINCT FROM p_cohort_id
              AND staff.group_id IS NOT DISTINCT FROM p_group_id
              AND staff.duty = (CASE WHEN p_approve THEN 'reviewer' WHEN me_drafted THEN 'me' ELSE 'trainer' END)
        )) THEN
        RAISE EXCEPTION 'Current skill definition authority is required' USING ERRCODE = '42501';
    END IF;
    IF review_purpose IS NOT NULL THEN
        group_ref := int001_private.definition_review_ref(actor.tenant_id,actor.user_id,actor.auth_epoch,actor.session_id,
            p_program_id,p_cohort_id,p_group_id,p_drafter,review_purpose);
        IF group_ref IS NULL THEN
            RAISE EXCEPTION 'Current skill definition authority is required' USING ERRCODE = '42501';
        END IF;
    END IF;
    RETURN QUERY SELECT actor.tenant_id, actor.user_id, actor.auth_epoch, actor.active_role, group_ref;
END;
$$;

CREATE OR REPLACE FUNCTION audit.append_skill_transition(
    p_tenant_id uuid, p_actor_id uuid, p_actor_role text, p_skill_id uuid,
    p_previous_version integer, p_target_status text, p_reason_code text,
    p_justification_ref uuid, p_event_id text, p_request_id text, p_grant_ref uuid DEFAULT NULL,
    p_kind text DEFAULT 'skills', p_review_purpose text DEFAULT NULL, p_catalogue_version text DEFAULT NULL
) RETURNS void
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    IF p_event_id IS NULL OR p_request_id IS NULL
        OR p_event_id !~ '^[0-9a-f-]{36}$' OR p_request_id !~ '^[0-9a-f-]{36}$'
        OR (p_target_status IN ('submitted', 'approved', 'rejected', 'retired')
            AND (p_reason_code IS NULL OR p_reason_code COLLATE "C" !~ '^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$'))
        OR (p_target_status = 'draft' AND p_reason_code IS NOT NULL) THEN
        RAISE EXCEPTION 'Invalid skill transition audit references' USING ERRCODE = '23514';
    END IF;
    INSERT INTO audit.audit_event (
        tenant_id, id, occurred_at, event_type, actor_id, actor_role,
        resource_type, resource_id, action, outcome, reason_code,
        policy_version, reference, before_reference, after_reference, coi_result, justification_ref, versions
    ) VALUES (
        p_tenant_id, p_event_id, clock_timestamp(),
        CASE
            WHEN p_previous_version IS NULL THEN 'definition.drafted'
            WHEN p_target_status = 'draft' THEN 'definition.draft_updated'
            WHEN p_target_status = 'submitted' THEN 'definition.submitted'
            ELSE 'definition.' || p_target_status
        END,
        p_actor_id::text, p_actor_role,
        CASE WHEN p_kind IN ('instruments', 'attempt-policies', 'assessment-occurrences') THEN 'R08' ELSE 'R07' END,
        p_skill_id::text,
        CASE
            WHEN p_previous_version IS NULL THEN 'C'
            WHEN p_target_status IN ('approved', 'rejected', 'retired') THEN 'A'
            ELSE 'U'
        END,
        'succeeded', p_reason_code, 'qisha-access-matrix-1.0.0', p_request_id,
        p_skill_id::text || ':' || p_previous_version::text,
        p_skill_id::text || ':' || (coalesce(p_previous_version, 0) + 1)::text,
        CASE WHEN p_target_status IN ('approved','rejected','retired') THEN 'independent' END, p_justification_ref,
        (CASE WHEN p_grant_ref IS NULL THEN ARRAY[]::text[]
            ELSE ARRAY[(CASE WHEN p_review_purpose = 'r07_skill_group_review' THEN 'r07_group_review'
                ELSE p_review_purpose END) || ':' || p_grant_ref::text] END)
        || (CASE WHEN p_catalogue_version IS NULL OR p_catalogue_version = '1.0.0' THEN ARRAY[]::text[]
            ELSE ARRAY['m15.skill_definition_decision:' || p_catalogue_version] END)
    );
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Skill transition audit was not persisted' USING ERRCODE = '23514';
    END IF;
END;
$$;

CREATE OR REPLACE FUNCTION app.require_skill_definition_approval() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog
AS $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM defs.definition_approval AS approval
        JOIN audit.audit_event AS event
            ON (event.tenant_id, event.id) = (approval.tenant_id, approval.audit_ref)
        WHERE (approval.tenant_id, approval.artifact_type, approval.artifact_id,
               approval.content_sha256, approval.drafted_by, approval.approved_by)
            = (NEW.tenant_id, NEW.kind, NEW.id, NEW.content_sha256,
               NEW.drafted_by, NEW.approved_by)
          AND event.event_type = 'definition.approved'
          AND event.actor_id = NEW.approved_by::text
          AND event.actor_role = 'ExpertApprover'
          AND event.resource_type = CASE WHEN NEW.kind IN ('instruments', 'attempt-policies', 'assessment-occurrences')
              THEN 'R08' ELSE 'R07' END
          AND event.resource_id = NEW.id::text
          AND event.action = 'A'
          AND event.outcome = 'succeeded'
          AND event.before_reference = NEW.id::text || ':' || (NEW.version - 1)::text
          AND event.after_reference = NEW.id::text || ':' || NEW.version::text
          AND event.coi_result = 'independent'
          AND (defs.review_purpose(NEW.kind, 'approve', NEW.group_id) IS NULL
              OR int001_private.definition_review_matches(
                  NEW.tenant_id,NEW.program_id,NEW.cohort_id,NEW.group_id,NEW.approved_by,
                  NEW.drafted_by,event.occurred_at,event.versions,defs.review_purpose(NEW.kind, 'approve', NEW.group_id)
              ))
    ) THEN
        RAISE EXCEPTION 'Approved skill version requires its immutable approval record'
            USING ERRCODE = '23514';
    END IF;
    RETURN NULL;
END;
$$;

-- Synthetic and institutional use are exclusive per tenant. Only a maintainer writes either table.
CREATE TABLE defs.synthetic_tenant (
    tenant_id uuid PRIMARY KEY REFERENCES core.tenant(id),
    registered_reference text NOT NULL CHECK (btrim(registered_reference) <> ''),
    registered_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE TABLE defs.rubric_activation (
    tenant_id uuid NOT NULL,
    rubric_id uuid NOT NULL,
    content_sha256 text NOT NULL CHECK (content_sha256 ~ '^[0-9a-f]{64}$'),
    authority_reference text NOT NULL CHECK (btrim(authority_reference) <> ''),
    activated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (tenant_id, rubric_id),
    FOREIGN KEY (tenant_id, rubric_id) REFERENCES defs.skill_version(tenant_id, id)
);

CREATE FUNCTION competency.guard_gate() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    IF TG_OP <> 'INSERT' THEN
        RAISE EXCEPTION 'Competency gates are append-only' USING ERRCODE = '42501';
    END IF;
    PERFORM pg_advisory_xact_lock(hashtextextended(NEW.tenant_id::text, 4));
    IF TG_TABLE_NAME = 'synthetic_tenant' THEN
        PERFORM competency.require(
            NOT EXISTS (SELECT 1 FROM defs.rubric_activation a WHERE a.tenant_id = NEW.tenant_id)
            AND NOT EXISTS (SELECT 1 FROM defs.skill_version s WHERE s.tenant_id = NEW.tenant_id
                AND s.kind = 'rubrics' AND s.status = 'approved' AND s.content->>'provenance' = 'institutional'));
    ELSE
        PERFORM pg_advisory_xact_lock_shared(hashtextextended('competency.verification_environment', 4));
        PERFORM competency.require(
            NOT EXISTS (SELECT 1 FROM defs.synthetic_tenant t WHERE t.tenant_id = NEW.tenant_id)
            AND NOT competency.engineering_verification()
            AND EXISTS (SELECT 1 FROM defs.skill_version s
                WHERE (s.tenant_id, s.id, s.kind, s.status, s.content_sha256)
                    = (NEW.tenant_id, NEW.rubric_id, 'rubrics', 'approved', NEW.content_sha256)
                  AND s.content->>'provenance' = 'institutional'));
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER synthetic_tenant_guard BEFORE INSERT OR UPDATE OR DELETE ON defs.synthetic_tenant
    FOR EACH ROW EXECUTE FUNCTION competency.guard_gate();
CREATE TRIGGER rubric_activation_guard BEFORE INSERT OR UPDATE OR DELETE ON defs.rubric_activation
    FOR EACH ROW EXECUTE FUNCTION competency.guard_gate();

-- A synthetic rubric is approved only in a synthetic tenant, and only synthetic rubrics are approved there.
-- exclusion_violation is what the definition command already reports as a state conflict.
-- The isolated engineering-verification environment. No row, no synthetic competency: a tenant
-- marker alone enables nothing. The row is bound to the server's own cluster and database name.
CREATE TABLE defs.verification_environment (
    cluster_name text NOT NULL CHECK (cluster_name <> ''),
    database_name text NOT NULL CHECK (database_name <> ''),
    authority_reference text NOT NULL CHECK (authority_reference ~ '[^[:space:]]'),
    authorized_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (cluster_name, database_name)
);
CREATE FUNCTION competency.guard_environment() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    IF TG_OP <> 'INSERT' OR NOT (SELECT rolsuper FROM pg_catalog.pg_roles WHERE rolname = current_user) THEN
        RAISE EXCEPTION 'Verification environment authorization is closed' USING ERRCODE = '42501';
    END IF;
    PERFORM pg_advisory_xact_lock(hashtextextended('competency.verification_environment', 4));
    -- An isolated verification database never holds institutional activations.
    PERFORM competency.require(NOT EXISTS (SELECT 1 FROM defs.rubric_activation));
    RETURN NEW;
END;
$$;
CREATE TRIGGER verification_environment_guard BEFORE INSERT OR UPDATE OR DELETE ON defs.verification_environment
    FOR EACH ROW EXECUTE FUNCTION competency.guard_environment();

CREATE FUNCTION competency.engineering_verification() RETURNS boolean
LANGUAGE sql STABLE SET search_path = pg_catalog AS $$
    SELECT EXISTS (SELECT 1 FROM defs.verification_environment e
        WHERE e.cluster_name = current_setting('cluster_name', true) AND e.database_name = current_database());
$$;

CREATE FUNCTION competency.guard_rubric_approval() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    IF (NEW.content->>'provenance' = 'synthetic')
        IS DISTINCT FROM EXISTS (SELECT 1 FROM defs.synthetic_tenant t WHERE t.tenant_id = NEW.tenant_id)
       OR (NEW.content->>'provenance' = 'synthetic' AND NOT competency.engineering_verification()) THEN
        RAISE EXCEPTION 'Rubric provenance does not match the tenant' USING ERRCODE = '23P01';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER competency_rubric_approval BEFORE UPDATE ON defs.skill_version
    FOR EACH ROW WHEN (NEW.kind = 'rubrics' AND NEW.status = 'approved')
    EXECUTE FUNCTION competency.guard_rubric_approval();

-- Lets the definition command refuse with a state conflict before the trigger does.
CREATE FUNCTION app.m04_rubric_approvable(p_rubric uuid) RETURNS boolean
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = pg_catalog AS $$
BEGIN
    IF session_user <> 'qisha_app' THEN RAISE EXCEPTION 'application role required' USING ERRCODE = '42501'; END IF;
    RETURN EXISTS (
        SELECT 1 FROM defs.skill_version s
        WHERE (s.tenant_id, s.id, s.kind) = (app.current_tenant(), p_rubric, 'rubrics')
          AND (s.content->>'provenance' = 'synthetic')
              = EXISTS (SELECT 1 FROM defs.synthetic_tenant t WHERE t.tenant_id = s.tenant_id)
          AND (s.content->>'provenance' <> 'synthetic' OR competency.engineering_verification()));
END;
$$;

-- 'synthetic', 'institutional', or NULL: the rubric may not be used.
CREATE FUNCTION competency.rubric_provenance(p_tenant uuid, p_rubric uuid) RETURNS text
LANGUAGE sql STABLE SET search_path = pg_catalog AS $$
    SELECT CASE
        WHEN s.content->>'provenance' = 'synthetic' AND t.tenant_id IS NOT NULL
            AND competency.engineering_verification() THEN 'synthetic'
        WHEN s.content->>'provenance' = 'institutional' AND t.tenant_id IS NULL AND a.rubric_id IS NOT NULL
            THEN 'institutional'
    END
    FROM defs.skill_version s
    LEFT JOIN defs.synthetic_tenant t ON t.tenant_id = s.tenant_id
    LEFT JOIN defs.rubric_activation a
        ON (a.tenant_id, a.rubric_id, a.content_sha256) = (s.tenant_id, s.id, s.content_sha256)
    WHERE (s.tenant_id, s.id, s.kind, s.status) = (p_tenant, p_rubric, 'rubrics', 'approved');
$$;

ALTER TABLE defs.synthetic_tenant ENABLE ROW LEVEL SECURITY;
ALTER TABLE defs.synthetic_tenant FORCE ROW LEVEL SECURITY;
ALTER TABLE defs.rubric_activation ENABLE ROW LEVEL SECURITY;
ALTER TABLE defs.rubric_activation FORCE ROW LEVEL SECURITY;
CREATE POLICY synthetic_tenant_read ON defs.synthetic_tenant FOR SELECT TO qisha_f05_03_owner
    USING (tenant_id = app.current_tenant());
CREATE POLICY rubric_activation_read ON defs.rubric_activation FOR SELECT TO qisha_f05_03_owner
    USING (tenant_id = app.current_tenant());
REVOKE ALL ON defs.synthetic_tenant, defs.rubric_activation, defs.verification_environment FROM PUBLIC;
REVOKE ALL ON ALL FUNCTIONS IN SCHEMA competency FROM PUBLIC;
REVOKE ALL ON FUNCTION defs.checked_definition_content(text, text),
    defs.batch2_links_current(defs.skill_version), app.m04_rubric_approvable(uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION app.m04_rubric_approvable(uuid) TO qisha_app;
RESET ROLE;
