"""Restricted operator commands. Run only with the offline migrator credential."""

import argparse
from uuid import UUID

from sqlalchemy import Connection, create_engine, text

from app.core.config import MigrationSettings


def review(conn: Connection, action: str, subject: UUID, evidence: str | None = None) -> None:
    params = {"id": subject, "ref": evidence}
    if action == "guardian" and evidence and evidence.strip():
        conn.execute(
            text("""
            INSERT INTO loadlens.consents(profile_id,kind,version,evidence_ref)
            SELECT id,'guardian','v1',:ref FROM loadlens.profiles
            WHERE id=:id AND minor AND status='pending_guardian'
        """),
            params,
        )
        update = "SET status='active' WHERE minor AND status='pending_guardian'"
    elif action == "coach":
        update = "SET role='coach', status='active' WHERE NOT minor AND status='pending_coach'"
    elif action == "admin":
        update = "SET role='admin' WHERE NOT minor AND status='active' AND role <> 'admin'"
    elif action == "disable":
        update = "SET status='disabled' WHERE status <> 'disabled'"
    else:
        raise ValueError("Invalid action or missing evidence reference")
    result = conn.execute(
        text(f"UPDATE loadlens.profiles {update} AND id=:id AND deletion_requested_at IS NULL"),
        params,
    )
    if result.rowcount != 1:
        raise ValueError("No eligible account")
    conn.execute(
        text("""INSERT INTO loadlens.admin_events(id,action,target_id)
        VALUES(gen_random_uuid(),:action,:id)"""),
        {"action": "operator_" + action, "id": subject},
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["guardian", "coach", "admin", "disable"])
    parser.add_argument("subject", type=UUID)
    parser.add_argument("--evidence", help="Opaque guardian approval record reference")
    args = parser.parse_args()
    engine = create_engine(MigrationSettings().connection_url(), hide_parameters=True)
    with engine.begin() as conn:
        review(conn, args.action, args.subject, args.evidence)
