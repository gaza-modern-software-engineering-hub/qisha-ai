"""API-M-08: canonical idempotent aggregate command with closed projections."""
import json

from qisha.modules.m02.ports import postgres_request_context
from .aggregation_postgres import PostgresAggregationService, aggregate_command, AggregateCommandError


def _object(pairs):
    value={}
    for key,item in pairs:
        if key in value:
            raise ValueError("duplicate_field")
        value[key]=item
    return value


def create_aggregate_app(*,open_application,session_policy):
    service=PostgresAggregationService(open_application=open_application)
    def app(environ,start_response):
        status=202
        replay=False
        try:
            if environ.get("PATH_INFO")!="/api/v1/aggregate-runs":
                raise AggregateCommandError(404,"not_found")
            if environ.get("REQUEST_METHOD")!="POST":
                raise AggregateCommandError(405,"method_not_allowed")
            if environ.get("CONTENT_TYPE","").split(";",1)[0].strip().lower()!="application/json":
                raise AggregateCommandError(415,"unsupported_media_type")
            headers={key[5:].replace("_","-").lower():value for key,value in environ.items() if key.startswith("HTTP_")}
            normalized,proof,csrf,_=postgres_request_context(headers,session_policy)
            if normalized is None or not proof:
                raise AggregateCommandError(401,"unauthenticated")
            length=int(environ.get("CONTENT_LENGTH","0"))
            if not 0<length<=131072:
                raise AggregateCommandError(413,"payload_too_large")
            raw=environ["wsgi.input"].read(length)
            if len(raw)!=length:
                raise ValueError("truncated_request")
            body=json.loads(raw,object_pairs_hook=_object,parse_constant=lambda value:(_ for _ in ()).throw(ValueError()))
            payload,replay=aggregate_command(service,proof,csrf,normalized.get("idempotency-key"),body)
        except AggregateCommandError as error:
            status=error.status
            payload={"code":error.code}
        except (ValueError,TypeError,KeyError,UnicodeError):
            status=400
            payload={"code":"malformed_request"}
        except Exception:
            status=503
            payload={"code":"unavailable"}
        data=json.dumps(payload,separators=(",",":"),ensure_ascii=False).encode()
        response_headers=[("Content-Type","application/json; charset=utf-8"),("Cache-Control","no-store"),("Content-Length",str(len(data)))]
        if replay:response_headers.append(("Idempotent-Replayed","true"))
        labels={202:"Accepted",400:"Bad Request",401:"Unauthorized",403:"Forbidden",404:"Not Found",405:"Method Not Allowed",409:"Conflict",413:"Content Too Large",415:"Unsupported Media Type",422:"Unprocessable Entity",503:"Service Unavailable"}
        start_response(str(status)+" "+labels[status],response_headers)
        return [data]
    return app
