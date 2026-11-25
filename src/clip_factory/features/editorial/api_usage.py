"""What each API editor provider has spent this month, and the owner's monthly token limit for it."""

from typing import Any

from clip_factory.infrastructure.database import Database

from .runtime import EditorialFailure

Row = dict[str, Any]
_THIS_MONTH = "date_trunc('month', now() AT TIME ZONE 'UTC')::date"


class ApiUsageLedger:
    def __init__(self, database: Database) -> None:
        self.db = database

    def record(self, provider: str, usage: dict[str, Any]) -> None:
        """Count one call. Recorded even when the result is later refused, because it was billed."""
        with self.db.connection() as connection:
            connection.execute(
                "INSERT INTO api_usage(provider,month,calls,input_tokens,output_tokens,cost_usd) "
                f"VALUES(%s,{_THIS_MONTH},1,%s,%s,%s) "
                "ON CONFLICT(provider,month) DO UPDATE SET calls=api_usage.calls+1,"
                "input_tokens=api_usage.input_tokens+EXCLUDED.input_tokens,"
                "output_tokens=api_usage.output_tokens+EXCLUDED.output_tokens,"
                "cost_usd=CASE WHEN EXCLUDED.cost_usd IS NULL THEN api_usage.cost_usd "
                "ELSE COALESCE(api_usage.cost_usd,0)+EXCLUDED.cost_usd END,updated_at=now()",
                (
                    provider,
                    int(usage.get("input_tokens") or 0),
                    int(usage.get("output_tokens") or 0),
                    usage.get("cost_usd"),
                ),
            )

    def this_month(self) -> dict[str, Row]:
        """Usage and limit per provider that has either."""
        with self.db.connection() as connection:
            rows = connection.execute(
                "SELECT p.provider, u.calls, u.input_tokens, u.output_tokens, u.cost_usd, l.monthly_tokens "
                "FROM (SELECT provider FROM api_usage WHERE month=" + _THIS_MONTH + " "
                "UNION SELECT provider FROM api_token_limits) p "
                "LEFT JOIN api_usage u ON u.provider=p.provider AND u.month=" + _THIS_MONTH + " "
                "LEFT JOIN api_token_limits l ON l.provider=p.provider"
            ).fetchall()
        return {row["provider"]: row for row in rows}

    def set_limit(self, provider: str, monthly_tokens: int | None) -> None:
        with self.db.connection() as connection:
            if monthly_tokens is None:
                connection.execute("DELETE FROM api_token_limits WHERE provider=%s", (provider,))
            else:
                connection.execute(
                    "INSERT INTO api_token_limits(provider,monthly_tokens) VALUES(%s,%s) "
                    "ON CONFLICT(provider) DO UPDATE SET monthly_tokens=EXCLUDED.monthly_tokens,updated_at=now()",
                    (provider, monthly_tokens),
                )

    def guard(self, provider: str) -> None:
        """Refuse a call once the month's tokens reach the limit. The job waits like an exhausted quota."""
        with self.db.connection() as connection:
            row = connection.execute(
                "SELECT l.monthly_tokens, COALESCE(u.input_tokens+u.output_tokens,0) AS spent "
                "FROM api_token_limits l LEFT JOIN api_usage u "
                f"ON u.provider=l.provider AND u.month={_THIS_MONTH} WHERE l.provider=%s",
                (provider,),
            ).fetchone()
        if row is not None and row["spent"] >= row["monthly_tokens"]:
            raise EditorialFailure(
                "Monthly API token limit reached; raise it in Settings or wait for next month",
                state="waiting_quota",
                ambiguous=False,
            )
