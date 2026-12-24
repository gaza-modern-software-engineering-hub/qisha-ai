"""Replace learner identifiers that outlive governed deletion with references (revocation list, consumed evaluation reservations).

Reservations are final, so their trigger is switched off for this one rewrite; only member_keys changes. Runs in one transaction. There is no way back: the identifiers cannot
be recovered from the references, and code older than this revision would stop recognising revoked learners, so the downgrade refuses while converted data exists."""
import json

import sqlalchemy as sa
from alembic import op

import q21_base as bs
import q21_data as dt

revision = "0003"
down_revision = "0002"

TABLES = (("revocation_records", dt.hide_revocations), ("evaluation_reservations", dt.hide_reservation))


def _owner_sees_all_rows(on):
    for table, _ in (("tenants", None), ("platform_documents", None)) + TABLES:
        if table != "platform_documents":
            op.execute("ALTER TABLE qisha_ml.%s %s ROW LEVEL SECURITY" % (table, "NO FORCE" if on else "FORCE"))


def upgrade():
    conn = op.get_bind()
    _owner_sees_all_rows(True)
    meta = conn.execute(sa.text("SELECT payload FROM qisha_ml.platform_documents WHERE doc_key = 'platform.json'")).scalar()
    if meta is not None:
        nonce = json.loads(meta)["nonce"]
        op.execute("ALTER TABLE qisha_ml.evaluation_reservations DISABLE TRIGGER evaluation_reservations_final")
        for table, hide in TABLES:
            rows = conn.execute(sa.text("SELECT tenant_id, doc_key, payload FROM qisha_ml.%s" % table)).fetchall()
            for tenant, key, payload in rows:
                new = hide(nonce, tenant, json.loads(payload))
                conn.execute(sa.text("UPDATE qisha_ml.%s SET payload = :p, payload_sha256 = :s WHERE tenant_id = :t AND doc_key = :k" % table),
                             {"p": bs.canon(new), "s": bs.sha(new), "t": tenant, "k": key})
        op.execute("ALTER TABLE qisha_ml.evaluation_reservations ENABLE TRIGGER evaluation_reservations_final")
    _owner_sees_all_rows(False)


def downgrade():
    conn = op.get_bind()
    _owner_sees_all_rows(True)
    for table, mark in (("revocation_records", dt.LEARNER_REF), ("evaluation_reservations", dt.ROW_REF)):
        if conn.execute(sa.text("SELECT count(*) FROM qisha_ml.%s WHERE strpos(payload, :m) > 0" % table), {"m": '"' + mark}).scalar():
            raise RuntimeError("downgrade_refused:learner_references_cannot_be_reversed")
    _owner_sees_all_rows(False)
