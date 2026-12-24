-- Controlled disposable profile: M11 release history and history-aware disclosure (GR-010, FR-215/216).
-- Depends on canonical 030 and 045. The ledger holds member and contribution tokens, never metric values.
DO $$ BEGIN IF current_setting('cluster_name',true) IS DISTINCT FROM 'qisha_f05_03_disposable' THEN RAISE EXCEPTION 'disposable cluster required'; END IF; END $$;
CREATE SCHEMA m11_private AUTHORIZATION qisha_f05_03_owner;
REVOKE ALL ON SCHEMA m11_private FROM PUBLIC;
SET ROLE qisha_f05_03_owner;

CREATE TABLE m11_private.release_history (
 tenant_id uuid PRIMARY KEY REFERENCES core.tenant(id),
 state text NOT NULL CHECK (state IN ('complete','incomplete')),
 epoch bigint NOT NULL DEFAULT 0 CHECK (epoch >= 0),
 ledger_key bytea NOT NULL DEFAULT sha256(convert_to(gen_random_uuid()::text||gen_random_uuid()::text,'UTF8')),
 basis text NOT NULL CHECK (basis IN ('created_under_ledger','predates_ledger'))
);
CREATE TABLE gov.released_cell_ledger (
 tenant_id uuid NOT NULL REFERENCES m11_private.release_history(tenant_id),
 release_id uuid NOT NULL, cell_key text NOT NULL, measure_key text NOT NULL,
 cell_name text NOT NULL CHECK (cell_name IN ('E','K','V','A')),
 state text NOT NULL CHECK (state IN ('released','withheld')),
 k_applied integer NOT NULL CHECK (k_applied >= 5),
 history_epoch bigint NOT NULL, run_id uuid NOT NULL,
 manifest_sha256 text NOT NULL, fingerprint text NOT NULL,
 recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY (tenant_id, release_id, cell_name)
);
CREATE TABLE m11_private.release_member (
 tenant_id uuid NOT NULL, release_id uuid NOT NULL, cell_name text NOT NULL, member_token text NOT NULL,
 PRIMARY KEY (tenant_id, release_id, cell_name, member_token),
 FOREIGN KEY (tenant_id, release_id, cell_name) REFERENCES gov.released_cell_ledger
);
CREATE INDEX release_member_token ON m11_private.release_member (tenant_id, member_token);
-- Runs with identical evidence share one release.
CREATE TABLE m11_private.release_run (
 tenant_id uuid NOT NULL REFERENCES m11_private.release_history(tenant_id),
 run_id uuid NOT NULL, release_id uuid NOT NULL,
 PRIMARY KEY (tenant_id, run_id, release_id)
);
CREATE TABLE m11_private.release_contribution (
 tenant_id uuid NOT NULL REFERENCES m11_private.release_history(tenant_id),
 release_id uuid NOT NULL, kind text NOT NULL CHECK (kind IN ('delta','post','gap')),
 variable_key text NOT NULL,
 member_token text NOT NULL, contribution_token text NOT NULL,
 PRIMARY KEY (tenant_id, release_id, kind, member_token)
);
CREATE INDEX release_contribution_token ON m11_private.release_contribution (tenant_id, kind, member_token);

CREATE FUNCTION m11_private.reject_history_change() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
 RAISE EXCEPTION 'Release history is append-only';
END $$;
-- A history may only advance one epoch at a time and may only become less complete.
CREATE FUNCTION m11_private.guard_history() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
 IF TG_OP = 'DELETE' OR NEW.tenant_id <> OLD.tenant_id OR NEW.ledger_key <> OLD.ledger_key
    OR NEW.basis <> OLD.basis OR (NEW.state <> OLD.state AND NEW.state <> 'incomplete')
    OR NEW.epoch NOT IN (OLD.epoch, OLD.epoch + 1) THEN
  RAISE EXCEPTION 'Release history is append-only';
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER guard_release_history BEFORE UPDATE OR DELETE ON m11_private.release_history
 FOR EACH ROW EXECUTE FUNCTION m11_private.guard_history();
CREATE TRIGGER protect_cell_ledger BEFORE UPDATE OR DELETE ON gov.released_cell_ledger
 FOR EACH ROW EXECUTE FUNCTION m11_private.reject_history_change();
CREATE TRIGGER protect_release_member BEFORE UPDATE OR DELETE ON m11_private.release_member
 FOR EACH ROW EXECUTE FUNCTION m11_private.reject_history_change();
CREATE TRIGGER protect_release_run BEFORE UPDATE OR DELETE ON m11_private.release_run
 FOR EACH ROW EXECUTE FUNCTION m11_private.reject_history_change();
CREATE TRIGGER protect_release_contribution BEFORE UPDATE OR DELETE ON m11_private.release_contribution
 FOR EACH ROW EXECUTE FUNCTION m11_private.reject_history_change();

ALTER TABLE m11_private.release_history ENABLE ROW LEVEL SECURITY;
ALTER TABLE m11_private.release_history FORCE ROW LEVEL SECURITY;
ALTER TABLE gov.released_cell_ledger ENABLE ROW LEVEL SECURITY;
ALTER TABLE gov.released_cell_ledger FORCE ROW LEVEL SECURITY;
ALTER TABLE m11_private.release_member ENABLE ROW LEVEL SECURITY;
ALTER TABLE m11_private.release_member FORCE ROW LEVEL SECURITY;
ALTER TABLE m11_private.release_run ENABLE ROW LEVEL SECURITY;
ALTER TABLE m11_private.release_run FORCE ROW LEVEL SECURITY;
ALTER TABLE m11_private.release_contribution ENABLE ROW LEVEL SECURITY;
ALTER TABLE m11_private.release_contribution FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_owner ON m11_private.release_history TO qisha_f05_03_owner
 USING (tenant_id = app.current_tenant()) WITH CHECK (tenant_id = app.current_tenant());
-- A tenant is created before any session is bound to it.
CREATE POLICY tenant_genesis ON m11_private.release_history FOR INSERT TO qisha_f05_03_owner
 WITH CHECK (basis = 'created_under_ledger' AND epoch = 0);
CREATE POLICY tenant_owner ON gov.released_cell_ledger TO qisha_f05_03_owner
 USING (tenant_id = app.current_tenant()) WITH CHECK (tenant_id = app.current_tenant());
CREATE POLICY tenant_owner ON m11_private.release_member TO qisha_f05_03_owner
 USING (tenant_id = app.current_tenant()) WITH CHECK (tenant_id = app.current_tenant());
CREATE POLICY tenant_owner ON m11_private.release_run TO qisha_f05_03_owner
 USING (tenant_id = app.current_tenant()) WITH CHECK (tenant_id = app.current_tenant());
CREATE POLICY tenant_owner ON m11_private.release_contribution TO qisha_f05_03_owner
 USING (tenant_id = app.current_tenant()) WITH CHECK (tenant_id = app.current_tenant());
REVOKE ALL ON m11_private.release_history, m11_private.release_member, m11_private.release_run,
 m11_private.release_contribution,
 gov.released_cell_ledger FROM PUBLIC, qisha_app;

CREATE FUNCTION m11_private.open_history() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
BEGIN
 INSERT INTO m11_private.release_history(tenant_id,state,basis)
 VALUES(NEW.id,'complete','created_under_ledger');
 RETURN NEW;
END $$;
REVOKE ALL ON FUNCTION m11_private.open_history() FROM PUBLIC;

-- The single suppression decision. cells maps E/K/V/A to sorted member tokens;
-- contributions maps delta/post/gap to {member token: contribution token}.
-- Rule: across every released population, each set of persons that can be told
-- apart has at least k members. An empty complement is a cell of zero persons,
-- so it is below k too. Withheld member sets persist, and earlier values are
-- compared, across every measure and instrument code of the tenant: nothing
-- approved establishes that two codes are independent.
CREATE FUNCTION m11_private.apply_release(t uuid, p_cell_key text, p_measure text, p_variable text, p_cells jsonb,
  p_contributions jsonb, p_basis text, p_manifest text, p_run uuid)
RETURNS jsonb LANGUAGE plpgsql SET search_path = pg_catalog AS $$
DECLARE history record; k integer; fp text; prior uuid; new_release uuid;
DECLARE name text; size integer; ok boolean; k_of text;
DECLARE released text[] := ARRAY[]::text[]; stats text[] := ARRAY[]::text[];
BEGIN
 SELECT * INTO history FROM m11_private.release_history h WHERE h.tenant_id = t FOR UPDATE;
 IF NOT FOUND OR history.state <> 'complete' THEN
  RETURN jsonb_build_object('released','[]'::jsonb,'statistics','[]'::jsonb,'replay',false);
 END IF;
 -- The highest threshold ever applied to any of these persons persists.
 SELECT greatest(5, coalesce(max(l.k_applied),5)) INTO k
   FROM gov.released_cell_ledger l JOIN m11_private.release_member m USING (tenant_id,release_id,cell_name)
  WHERE l.tenant_id = t AND m.member_token IN (
   SELECT v FROM jsonb_each(p_cells) c, jsonb_array_elements_text(c.value) v);
 fp := encode(sha256(convert_to(jsonb_build_array(p_basis,p_cells,p_contributions)::text,'UTF8')),'hex');

 SELECT l.release_id INTO prior FROM gov.released_cell_ledger l
  WHERE l.tenant_id = t AND l.cell_key = p_cell_key AND l.fingerprint = fp
  GROUP BY l.release_id, l.history_epoch HAVING min(l.k_applied) >= k
  ORDER BY l.history_epoch DESC LIMIT 1;
 IF FOUND THEN
  INSERT INTO m11_private.release_run(tenant_id,run_id,release_id) VALUES(t,p_run,prior) ON CONFLICT DO NOTHING;
  RETURN jsonb_build_object('replay',true,'release_id',prior,
   'released',(SELECT coalesce(jsonb_agg(l.cell_name ORDER BY l.cell_name),'[]'::jsonb)
                 FROM gov.released_cell_ledger l
                WHERE l.tenant_id = t AND l.release_id = prior AND l.state = 'released'),
   'statistics',(SELECT coalesce(jsonb_agg(DISTINCT c.kind),'[]'::jsonb)
                   FROM m11_private.release_contribution c WHERE c.tenant_id = t AND c.release_id = prior));
 END IF;

 FOREACH name IN ARRAY ARRAY['E','K','V','A'] LOOP
  size := jsonb_array_length(p_cells->name);
  ok := size >= k;
  IF name IN ('K','V') THEN
   ok := ok AND 'E' = ANY(released) AND jsonb_array_length(p_cells->'E') - size >= k;
  END IF;
  -- Equal K and V would show that nobody lacks a first result.
  IF name = 'V' AND 'K' = ANY(released) THEN ok := ok AND p_cells->'K' <> p_cells->'V'; END IF;
  -- Attainment is an outcome: a homogeneous or nearly homogeneous split discloses individuals.
  IF name = 'A' THEN ok := ok AND 'V' = ANY(released) AND jsonb_array_length(p_cells->'V') - size >= k; END IF;
  -- Suppression persists for an equivalent identity, under this key or for the same persons.
  -- A new instrument code gives no independence: no approved lineage record exists.
  ok := ok AND NOT EXISTS (SELECT 1 FROM gov.released_cell_ledger l
    WHERE l.tenant_id = t AND l.cell_key = p_cell_key AND l.cell_name = name AND l.state = 'withheld');
  ok := ok AND NOT EXISTS (
    SELECT 1 FROM gov.released_cell_ledger l JOIN m11_private.release_member m USING (tenant_id,release_id,cell_name)
     WHERE l.tenant_id = t AND l.state = 'withheld' AND l.cell_name = name
     GROUP BY l.release_id, l.cell_name
    HAVING array_agg(m.member_token ORDER BY m.member_token COLLATE "C")
         = ARRAY(SELECT v FROM jsonb_array_elements_text(p_cells->name) v ORDER BY v COLLATE "C"));
  -- Attainment once withheld for these scored persons stays withheld under any code,
  -- whatever the new attainment set is, including when the withheld set was empty.
  IF name = 'A' AND ok THEN
   ok := NOT EXISTS (
    SELECT 1 FROM gov.released_cell_ledger a
      JOIN gov.released_cell_ledger v ON v.tenant_id = a.tenant_id AND v.release_id = a.release_id
       AND v.cell_name = 'V' AND v.state = 'released'
      JOIN m11_private.release_member m ON m.tenant_id = v.tenant_id AND m.release_id = v.release_id
       AND m.cell_name = v.cell_name
     WHERE a.tenant_id = t AND a.cell_name = 'A' AND a.state = 'withheld'
     GROUP BY a.release_id
    HAVING array_agg(m.member_token ORDER BY m.member_token COLLATE "C")
         = ARRAY(SELECT v2 FROM jsonb_array_elements_text(p_cells->'V') v2 ORDER BY v2 COLLATE "C"));
  END IF;
  IF ok THEN
   ok := NOT EXISTS (
    SELECT 1 FROM (
     SELECT pops.token, array_agg(DISTINCT pops.pop ORDER BY pops.pop) AS signature FROM (
       SELECT m.member_token AS token, m.release_id::text||':'||m.cell_name AS pop
         FROM gov.released_cell_ledger l JOIN m11_private.release_member m USING (tenant_id,release_id,cell_name)
        WHERE l.tenant_id = t AND l.state = 'released'
       UNION ALL
       SELECT v, 'new:'||n FROM unnest(released || name) n, jsonb_array_elements_text(p_cells->n) v
     ) pops GROUP BY pops.token
    ) atoms GROUP BY atoms.signature HAVING count(*) < k);
  END IF;
  IF ok THEN released := released || name; END IF;
 END LOOP;

 -- A statistic is withheld if any contributor was previously released with another value.
 FOREACH name IN ARRAY ARRAY['delta','post','gap'] LOOP
  k_of := CASE name WHEN 'delta' THEN 'K' ELSE 'A' END;
  ok := p_contributions ? name AND k_of = ANY(released);
  ok := ok AND NOT EXISTS (
    SELECT 1 FROM m11_private.release_contribution c
      JOIN jsonb_each_text(p_contributions->name) n ON n.key = c.member_token
     WHERE c.tenant_id = t AND c.kind = name AND c.contribution_token <> n.value);
  IF ok THEN stats := stats || name; END IF;
 END LOOP;

 new_release := gen_random_uuid();
 UPDATE m11_private.release_history h SET epoch = h.epoch + 1 WHERE h.tenant_id = t;
 INSERT INTO gov.released_cell_ledger(tenant_id,release_id,cell_key,measure_key,cell_name,state,k_applied,
   history_epoch,run_id,manifest_sha256,fingerprint)
 SELECT t,new_release,p_cell_key,p_measure,n,CASE WHEN n = ANY(released) THEN 'released' ELSE 'withheld' END,
   k,history.epoch+1,p_run,p_manifest,fp FROM unnest(ARRAY['E','K','V','A']) n;
 INSERT INTO m11_private.release_run(tenant_id,run_id,release_id) VALUES(t,p_run,new_release);
 INSERT INTO m11_private.release_member
 SELECT t,new_release,c.key,v FROM jsonb_each(p_cells) c, jsonb_array_elements_text(c.value) v;
 INSERT INTO m11_private.release_contribution(tenant_id,release_id,kind,variable_key,member_token,contribution_token)
 SELECT t,new_release,s,p_variable,n.key,n.value FROM unnest(stats) s, jsonb_each_text(p_contributions->s) n;
 RETURN jsonb_build_object('replay',false,'release_id',new_release,
   'released',to_jsonb(released),'statistics',to_jsonb(stats));
END $$;
REVOKE ALL ON FUNCTION m11_private.apply_release(uuid,text,text,text,jsonb,jsonb,text,text,uuid) FROM PUBLIC, qisha_app;

-- Resolves a run id to its exact authorized scope; unknown and foreign look alike.
-- A run may be described only while a complete history holds a release for it.
CREATE FUNCTION m11_private.has_release(t uuid, p_run uuid) RETURNS boolean
LANGUAGE sql STABLE SET search_path = pg_catalog AS $$
 SELECT EXISTS (SELECT 1 FROM m11_private.release_run r
   JOIN m11_private.release_history h ON h.tenant_id=r.tenant_id AND h.state='complete'
   JOIN gov.released_cell_ledger l ON (l.tenant_id,l.release_id)=(r.tenant_id,r.release_id) AND l.state='released'
  WHERE r.tenant_id=t AND r.run_id=p_run)
$$;
REVOKE ALL ON FUNCTION m11_private.has_release(uuid,uuid) FROM PUBLIC, qisha_app;

CREATE FUNCTION app.m11_resolve_run(proof text, p_run uuid) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE actor record; request jsonb; dates daterange;
BEGIN
 IF session_user <> 'qisha_app' THEN RAISE EXCEPTION 'release unavailable' USING ERRCODE='42501'; END IF;
 SELECT * INTO actor FROM app.lock_int001_session(proof);
 IF NOT FOUND THEN RETURN jsonb_build_object('session',false); END IF;
 BEGIN
  SELECT jsonb_build_object('tenant_id',r.tenant_id,'program_id',r.program_id,'cohort_id',r.cohort_id,
     'group_id',r.group_id,'roster_version_id',r.roster_version_id,'run_id',r.id) INTO request
    FROM measure.calculation_run r WHERE r.tenant_id=actor.tenant_id AND r.id=p_run;
  IF request IS NULL THEN RAISE EXCEPTION 'release unavailable' USING ERRCODE='42501'; END IF;
  PERFORM measure.authorize_aggregate_scopes(proof, jsonb_build_array(request));
 EXCEPTION WHEN insufficient_privilege THEN
  INSERT INTO audit.audit_event(tenant_id,id,occurred_at,event_type,actor_id,actor_role,
      resource_type,action,outcome,reason_code,policy_version)
  VALUES(actor.tenant_id,gen_random_uuid()::text,clock_timestamp(),'access.decision',
      actor.user_id::text,actor.active_role,'R13','R','denied','result_unavailable',
      'qisha-access-matrix-1.0.0');
  RETURN NULL;
 END;
 SELECT c.period INTO dates FROM core.cohort c
  WHERE c.tenant_id=actor.tenant_id AND c.id=(request->>'cohort_id')::uuid;
 RETURN jsonb_build_object('request',request,'released',m11_private.has_release(actor.tenant_id,p_run),
   'period_start',lower(dates)::text,'period_end',upper(dates)::text);
END $$;
REVOKE ALL ON FUNCTION app.m11_resolve_run(text,uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION app.m11_resolve_run(text,uuid) TO qisha_app;

-- Taken first in a release transaction: tenant releases are serialized.
CREATE FUNCTION app.m11_lock_release_history(proof text) RETURNS bigint
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE actor record; current_epoch bigint;
BEGIN
 IF session_user <> 'qisha_app' THEN RAISE EXCEPTION 'release unavailable' USING ERRCODE='42501'; END IF;
 SELECT * INTO actor FROM app.lock_int001_session(proof);
 IF NOT FOUND THEN RETURN NULL; END IF;
 SELECT h.epoch INTO current_epoch FROM m11_private.release_history h
  WHERE h.tenant_id = actor.tenant_id FOR UPDATE;
 RETURN current_epoch;
END $$;
REVOKE ALL ON FUNCTION app.m11_lock_release_history(text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION app.m11_lock_release_history(text) TO qisha_app;

-- Runs for listing: current, released, and in scopes the caller is assigned to.
CREATE FUNCTION app.m11_list_runs(proof text, after_run uuid, page_size integer, filters jsonb) RETURNS uuid[]
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE actor record; scope record; allowed jsonb := '[]'; refused boolean := false;
BEGIN
 IF session_user <> 'qisha_app' THEN RAISE EXCEPTION 'release unavailable' USING ERRCODE='42501'; END IF;
 SELECT * INTO actor FROM app.lock_int001_session(proof);
 IF NOT FOUND THEN RETURN NULL; END IF;
 FOR scope IN SELECT DISTINCT r.tenant_id,r.program_id,r.cohort_id,r.group_id,r.roster_version_id
     FROM measure.calculation_run r WHERE r.tenant_id=actor.tenant_id
      AND r.program_id = coalesce((filters->>'program_id')::uuid,r.program_id)
      AND r.cohort_id = coalesce((filters->>'cohort_id')::uuid,r.cohort_id)
      AND r.group_id = coalesce((filters->>'group_id')::uuid,r.group_id) LOOP
  BEGIN
   PERFORM measure.authorize_aggregate_scopes(proof, jsonb_build_array(to_jsonb(scope)));
   allowed := allowed || jsonb_build_array(to_jsonb(scope));
  EXCEPTION WHEN insufficient_privilege THEN refused := true;
  END;
 END LOOP;
 IF refused AND allowed = '[]' THEN
  INSERT INTO audit.audit_event(tenant_id,id,occurred_at,event_type,actor_id,actor_role,
      resource_type,action,outcome,reason_code,policy_version)
  VALUES(actor.tenant_id,gen_random_uuid()::text,clock_timestamp(),'access.decision',
      actor.user_id::text,actor.active_role,'R13','R','denied','result_unavailable',
      'qisha-access-matrix-1.0.0');
 END IF;
 RETURN ARRAY(SELECT r.id FROM measure.calculation_run r
   JOIN jsonb_to_recordset(allowed) a(tenant_id uuid,program_id uuid,cohort_id uuid,group_id uuid,roster_version_id uuid)
     USING (tenant_id,program_id,cohort_id,group_id,roster_version_id)
  WHERE (after_run IS NULL OR r.id > after_run) AND m11_private.has_release(r.tenant_id,r.id)
    AND NOT EXISTS (SELECT 1 FROM measure.result_status_event e WHERE (e.tenant_id,e.run_id)=(r.tenant_id,r.id))
  ORDER BY r.id LIMIT page_size);
END $$;
REVOKE ALL ON FUNCTION app.m11_list_runs(text,uuid,integer,jsonb) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION app.m11_list_runs(text,uuid,integer,jsonb) TO qisha_app;

-- candidate: {"manifest": sha, "basis": text, "cells": {E,K,V,A: [trainee ids]},
--             "contributions": {delta,post,gap: {trainee id: canonical value}}}
CREATE FUNCTION app.m11_record_release(proof text, request jsonb, candidate jsonb) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE actor record; run record; secret bytea; eligible text[]; cells jsonb := '{}'; contributions jsonb := '{}';
DECLARE name text; members text[]; decision jsonb; measure_id text; variable_id text;
BEGIN
 IF session_user <> 'qisha_app' THEN RAISE EXCEPTION 'release unavailable' USING ERRCODE='42501'; END IF;
 PERFORM measure.authorize_aggregate_scopes(proof, jsonb_build_array(request));
 SELECT * INTO actor FROM app.lock_int001_session(proof);
 SELECT r.* INTO run FROM measure.calculation_run r
  WHERE r.tenant_id=(request->>'tenant_id')::uuid AND r.program_id=(request->>'program_id')::uuid
    AND r.cohort_id=(request->>'cohort_id')::uuid AND r.group_id=(request->>'group_id')::uuid
    AND r.roster_version_id=(request->>'roster_version_id')::uuid AND r.id=(request->>'run_id')::uuid
  FOR SHARE;
 IF NOT FOUND OR run.input_manifest_sha256 IS DISTINCT FROM candidate->>'manifest'
    OR EXISTS (SELECT 1 FROM measure.result_status_event e WHERE (e.tenant_id,e.run_id)=(run.tenant_id,run.id)) THEN
  RAISE EXCEPTION 'release unavailable' USING ERRCODE='42501';
 END IF;
 SELECT h.ledger_key INTO secret FROM m11_private.release_history h WHERE h.tenant_id=actor.tenant_id FOR UPDATE;

 DELETE FROM measure.aggregate_read_context c WHERE c.backend=pg_backend_pid() AND c.transaction_id=txid_current();
 INSERT INTO measure.aggregate_read_context
 VALUES(pg_backend_pid(),txid_current(),run.tenant_id,run.program_id,run.roster_version_id,run.batch_id,run.id);
 eligible := ARRAY(SELECT m.trainee_id::text FROM core.roster_membership m
   WHERE m.tenant_id=run.tenant_id AND m.program_id=run.program_id AND m.roster_id=run.roster_version_id
     AND m.eligible ORDER BY m.trainee_id::text COLLATE "C");
 -- A measure is the instrument and skill-map family, not one approved version of them.
 SELECT CASE WHEN i.code IS NOT NULL
      AND (s.code IS NOT NULL OR NOT b.destination->'versions' ? 'skill-maps')
     THEN jsonb_build_array(i.namespace,i.code,s.namespace,s.code,
       coalesce(b.destination->>'measurement_mode','scored'),b.destination->'versions' ? 'targets')::text END,
     jsonb_build_array(i.namespace,i.code)::text
   INTO measure_id, variable_id
   FROM "import".import_batch b
   LEFT JOIN defs.skill_version i ON i.tenant_id=b.tenant_id
     AND i.id=(b.destination->'versions'->'instruments'->>'id')::uuid
   LEFT JOIN defs.skill_version s ON s.tenant_id=b.tenant_id
     AND s.id=(b.destination->'versions'->'skill-maps'->>'id')::uuid
  WHERE b.tenant_id=run.tenant_id AND b.id=run.batch_id;
 IF measure_id IS NULL THEN RAISE EXCEPTION 'release unavailable' USING ERRCODE='42501'; END IF;
 DELETE FROM measure.aggregate_read_context c WHERE c.backend=pg_backend_pid() AND c.transaction_id=txid_current();

 -- The application derives K, V and A from evidence; the database bounds them by the roster.
 FOREACH name IN ARRAY ARRAY['E','K','V','A'] LOOP
  members := ARRAY(SELECT v FROM jsonb_array_elements_text(candidate->'cells'->name) v ORDER BY v COLLATE "C");
  IF cardinality(members) <> (SELECT count(DISTINCT m) FROM unnest(members) m)
     OR NOT members <@ eligible
     OR (name='E' AND members IS DISTINCT FROM eligible)
     OR (name='A' AND NOT members <@ ARRAY(SELECT v FROM jsonb_array_elements_text(candidate->'cells'->'V') v)) THEN
   RAISE EXCEPTION 'release unavailable' USING ERRCODE='42501';
  END IF;
  cells := cells || jsonb_build_object(name, to_jsonb(ARRAY(
    SELECT q.token FROM (
      SELECT encode(sha256(secret||convert_to(run.program_id::text||':'||m,'UTF8')),'hex') AS token
        FROM unnest(members) m) q ORDER BY q.token COLLATE "C")));
 END LOOP;
 FOR name IN SELECT jsonb_object_keys(candidate->'contributions') LOOP
  contributions := contributions || jsonb_build_object(name, coalesce((
    SELECT jsonb_object_agg(encode(sha256(secret||convert_to(run.program_id::text||':'||c.key,'UTF8')),'hex'),
                            encode(sha256(secret||convert_to(name||':'||c.value,'UTF8')),'hex'))
      FROM jsonb_each_text(candidate->'contributions'->name) c), '{}'::jsonb));
 END LOOP;

 decision := m11_private.apply_release(run.tenant_id,
   concat_ws(':',run.program_id,run.cohort_id,run.group_id,measure_id), measure_id, variable_id,
   cells, contributions, candidate->>'basis', run.input_manifest_sha256, run.id);
 INSERT INTO audit.audit_event(tenant_id,id,occurred_at,event_type,actor_id,actor_role,
     resource_type,resource_id,action,outcome,policy_version,reference)
 VALUES(actor.tenant_id,gen_random_uuid()::text,clock_timestamp(),
     CASE WHEN (decision->>'replay')::boolean THEN 'disclosure.replay' ELSE 'disclosure.release_decision' END,
     actor.user_id::text,actor.active_role,'R13',run.id::text,'R','permitted',
     'qisha-access-matrix-1.0.0',decision->>'release_id');
 RETURN decision;
END $$;
REVOKE ALL ON FUNCTION app.m11_record_release(text,jsonb,jsonb) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION app.m11_record_release(text,jsonb,jsonb) TO qisha_app;

RESET ROLE;
CREATE TRIGGER open_release_history AFTER INSERT ON core.tenant
 FOR EACH ROW EXECUTE FUNCTION m11_private.open_history();
-- Existing tenants have unrecorded releases and stay withheld. No path marks them complete.
INSERT INTO m11_private.release_history(tenant_id,state,basis)
 SELECT id,'incomplete','predates_ledger' FROM core.tenant;
