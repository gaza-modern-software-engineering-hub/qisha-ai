"""Compose canonical R13 authority and exact M06 aggregation safely."""
from qisha.modules.m02.ports import (
    read_postgres_aggregate_inputs, resolve_postgres_aggregate_sources,
    commit_postgres_aggregate, postgres_current_session,
)
from uuid import UUID
import json
from psycopg import Error as DatabaseError
from psycopg.rows import tuple_row
from qisha.modules.m12.contracts import AuditEvent, AuditOutcome
from qisha.modules.m12.ports import append_postgres_event
from uuid import uuid4
from qisha.modules.m06.ports import aggregate_authorized_rows


class PostgresAggregationService:
    """Current M01/M03 authority is concrete SQL, never a permit callback.

    Product M11 history-backed release proof is not yet available for joint
    group aggregates. This operation therefore computes and acknowledges
    valid inputs with fixed withheld slots; it never exposes exact evidence.
    """
    def __init__(self, *, open_application):
        if not callable(open_application):
            raise ValueError("application_transaction_required")
        self._open = open_application

    def aggregate(self, session_proof, requests, *, language="en"):
        failure = None
        with self._open(session_proof) as sql:
            rows = read_postgres_aggregate_inputs(sql, session_proof, requests)
            try:
                result = aggregate_authorized_rows(requests, rows, language=language)
            except (PermissionError, ValueError, TypeError, KeyError):
                # Commit the concrete SQL access decision before uniform denial.
                # No exception may roll back the durable denial audit event.
                failure = PermissionError("aggregate_unavailable")
        if failure is not None:
            raise failure
        return result


class AggregateCommandError(Exception):
    def __init__(self,status,code):
        super().__init__(code)
        self.status,self.code=status,code


def _command_request(body):
    if type(body) is not dict or set(body)!={"component_scopes","version_set"}:
        raise AggregateCommandError(422,"validation_failed")
    components,versions=body["component_scopes"],body["version_set"]
    required={"post_instrument_version_id","post_occurrence_id","attempt_policy_version_id"}
    allowed=required|{"roster_version_id","pre_instrument_version_id","pre_occurrence_id","map_version_id","target_version_id"}
    if (type(components) is not list or not 2<=len(components)<=100
            or type(versions) is not dict or not required<=set(versions)<=allowed):
        raise AggregateCommandError(422,"validation_failed")
    try:
        normalized_versions={key:str(UUID(value)) for key,value in versions.items()}
        normalized=[]
        for component in components:
            if (type(component) is not dict or not {"program_id","cohort_id","group_id"}<=set(component)
                    or set(component)-{"program_id","cohort_id","group_id","roster_version_id"}):
                raise ValueError
            item={key:str(UUID(value)) for key,value in component.items()}
            if "roster_version_id" not in item:
                item["roster_version_id"]=normalized_versions["roster_version_id"]
            if ("roster_version_id" in normalized_versions
                    and item["roster_version_id"]!=normalized_versions["roster_version_id"]):
                raise ValueError
            normalized.append(item)
    except (ValueError,KeyError,TypeError,AttributeError):
        raise AggregateCommandError(422,"validation_failed") from None
    normalized.sort(key=lambda row:json.dumps(row,sort_keys=True))
    return {"component_scopes":normalized,"version_set":normalized_versions}


def _version_pins(rows, versions):
    fields={"post_instrument_version_id":"instruments","pre_instrument_version_id":"instruments",
            "map_version_id":"skill-maps","target_version_id":"targets","attempt_policy_version_id":"attempt-policies"}
    for row in rows:
        destination=row[5]
        definitions=destination.get("versions",{})
        for field,kind in fields.items():
            if field in versions and versions[field]!=definitions.get(kind,{}).get("id"):
                raise AggregateCommandError(422,"INCOMPATIBLE_GROUPS")
        for field,occasion in (("post_occurrence_id","post"),("pre_occurrence_id","pre")):
            if field in versions and versions[field]!=destination.get("validation",{}).get("occurrences",{}).get(occasion):
                raise AggregateCommandError(422,"INCOMPATIBLE_GROUPS")


def aggregate_command(service, proof, csrf, key, body):
    if not isinstance(key,str) or not 1<=len(key)<=128 or not key.isascii() or any(ord(c)<33 or ord(c)>126 for c in key):
        raise AggregateCommandError(400,"idempotency_key_required")
    request=_command_request(body)
    failure=None
    denial_recorded=False
    with service._open(proof) as sql:
        actor=postgres_current_session(sql,proof)
        if actor is None:
            failure=AggregateCommandError(401,"unauthenticated")
        elif actor.role.value!="MEOfficer":
            failure=AggregateCommandError(403,"forbidden")
        else:
            with sql.cursor(row_factory=tuple_row) as cursor:
                valid=cursor.execute("SELECT app.int001_csrf_valid(%s,%s)",(proof,csrf)).fetchone()[0]
            if not valid:
                failure=AggregateCommandError(403,"csrf_rejected")
        if failure is None:
            resolved=resolve_postgres_aggregate_sources(sql,proof,csrf,request["component_scopes"])
            if resolved is None or isinstance(resolved,dict):
                denial_recorded=isinstance(resolved,dict)
                failure=AggregateCommandError(404,"not_found")
            else:
                rows=read_postgres_aggregate_inputs(sql,proof,resolved)
                denial_recorded=any(row[0] is None for row in rows)
                try:
                    if len(rows)!=len(resolved) or any(row[0] is None for row in rows):
                        raise AggregateCommandError(404,"not_found")
                    if len({str(row[0]) for row in rows})!=len(rows):
                        raise AggregateCommandError(422,"overlapping_participants")
                    _version_pins(rows,request["version_set"])
                    aggregate_authorized_rows(resolved,rows)
                    # A savepoint preserves the prior durable access decisions
                    # if a canonical idempotency/source race refuses the commit.
                    with sql.transaction():
                        receipt=commit_postgres_aggregate(sql,proof,csrf,key,request,resolved)
                    if receipt is None:
                        raise AggregateCommandError(503,"unavailable")
                    response=({"state":"withheld"},bool(receipt[1]))
                except AggregateCommandError as error:
                    failure=error
                except ValueError as error:
                    code="overlapping_participants" if "OVERLAPPING" in str(error) else "INCOMPATIBLE_GROUPS"
                    failure=AggregateCommandError(422,code)
                except (PermissionError,KeyError,TypeError):
                    failure=AggregateCommandError(404,"not_found")
                except DatabaseError as error:
                    message=getattr(error.diag,"message_primary","")
                    if error.sqlstate=="23505":
                        failure=AggregateCommandError(409,"idempotency_conflict")
                    elif error.sqlstate=="23514" and message in {"INCOMPATIBLE_GROUPS","overlapping_participants"}:
                        failure=AggregateCommandError(422,message)
                    elif error.sqlstate=="42501":
                        failure=AggregateCommandError(404,"not_found")
                    else:
                        failure=AggregateCommandError(503,"unavailable")
        if failure is not None and actor is not None and not denial_recorded:
            with sql.cursor(row_factory=tuple_row) as cursor:
                now=cursor.execute("SELECT clock_timestamp()").fetchone()[0]
            event=AuditEvent(event_id=str(uuid4()),occurred_at=now,event_type="access.decision",
                tenant_id=actor.tenant_id,actor_id=actor.user_id,actor_role=actor.role.value,
                resource_type="R13",resource_id=None,action="R",outcome=AuditOutcome.DENIED,
                reason_code=failure.code,policy_version=None,reference=None,before_reference=None,
                after_reference=None,coi_result=None)
            if not append_postgres_event(sql,event):
                raise OSError("aggregate_audit_unavailable")
    if failure is not None:
        raise failure
    return response
