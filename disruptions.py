#!/usr/bin/env python3
"""Check and store disruptions for Skyss boat line 490."""

import re
import sqlite3
import sys
from collections.abc import Mapping
from datetime import datetime, timezone

import requests


API_URL = "https://api.entur.io/realtime/v1/rest/sx"
DATASET_ID = "SKY"
LINE_NUMBER = "490"
LINE_REF = f"{DATASET_ID}:Line:{LINE_NUMBER}"
CLIENT_NAME = "personal-line-490-checker"
DB_FILE = "situations.sqlite"

SERVICE_JOURNEY_PATTERN = re.compile(
    rf"^{re.escape(DATASET_ID)}:ServiceJourney:"
    rf"{re.escape(LINE_NUMBER)}(?:-|$)"
)

DATABASE_SCHEMA = """
CREATE TABLE IF NOT EXISTS disruption_history (
    situation_id TEXT NOT NULL,
    status       TEXT NOT NULL
                 CHECK (status IN ('open', 'closed')),
    timestamp    TEXT NOT NULL,
    start_time   TEXT,
    end_time     TEXT,
    message      TEXT NOT NULL,

    PRIMARY KEY (situation_id, timestamp)
) WITHOUT ROWID;

CREATE INDEX IF NOT EXISTS disruption_history_status_idx
    ON disruption_history (status, timestamp);

CREATE INDEX IF NOT EXISTS disruption_history_start_time_idx
    ON disruption_history (start_time);
"""


def as_list(value):
    """Normalize an absent, singular, or list-valued field."""
    if value is None:
        return []

    if isinstance(value, list):
        return value

    return [value]


def text_value(value):
    """Extract a plain string from a SIRI field."""
    if value is None:
        return ""

    if isinstance(value, str):
        return value.strip()

    if isinstance(value, Mapping):
        for key in ("value", "Value", "#text"):
            possible_value = value.get(key)

            if possible_value is not None:
                return str(possible_value).strip()

        return ""

    return str(value).strip()


def translated_text(value):
    """Extract readable text from a multilingual SIRI field."""
    if isinstance(value, str):
        return value.strip()

    entries = as_list(value)
    preferred_languages = (
        "nob",
        "nno",
        "nor",
        "no",
        "eng",
        "en",
    )

    for preferred_language in preferred_languages:
        for entry in entries:
            if not isinstance(entry, Mapping):
                continue

            language = (
                entry.get("lang")
                or entry.get("Language")
            )
            text = (
                entry.get("value")
                or entry.get("Value")
                or entry.get("#text")
            )

            if language == preferred_language and text:
                return str(text).strip()

    for entry in entries:
        result = text_value(entry)

        if result:
            return result

    return ""


def affects_line(value):
    """Return True when an Affects object refers to Line 490."""
    if isinstance(value, Mapping):
        for key, child in value.items():
            if key == "LineRef":
                for reference in as_list(child):
                    if text_value(reference) == LINE_REF:
                        return True

            elif key == "DatedVehicleJourneyRef":
                for reference in as_list(child):
                    journey_ref = text_value(reference)

                    if SERVICE_JOURNEY_PATTERN.match(journey_ref):
                        return True

            if affects_line(child):
                return True

    elif isinstance(value, list):
        for child in value:
            if affects_line(child):
                return True

    return False


def situation_elements(payload):
    """Yield every PtSituationElement in the response."""
    siri = payload.get("Siri", {})

    if not isinstance(siri, Mapping):
        return

    service_delivery = siri.get("ServiceDelivery", {})

    if not isinstance(service_delivery, Mapping):
        return

    deliveries = as_list(
        service_delivery.get("SituationExchangeDelivery")
    )

    for delivery in deliveries:
        if not isinstance(delivery, Mapping):
            continue

        situations_containers = as_list(
            delivery.get("Situations")
        )

        for situations in situations_containers:
            if not isinstance(situations, Mapping):
                continue

            elements = as_list(
                situations.get("PtSituationElement")
            )

            for situation in elements:
                if isinstance(situation, Mapping):
                    yield situation


def parse_validity_periods(value):
    """Parse one or more SIRI validity periods."""
    periods = []

    for period_value in as_list(value):
        if not isinstance(period_value, Mapping):
            continue

        start_time = text_value(
            period_value.get("StartTime")
        )
        end_time = text_value(
            period_value.get("EndTime")
        )

        if not start_time and not end_time:
            continue

        periods.append(
            {
                "start_time": start_time,
                "end_time": end_time,
            }
        )

    return periods


def parse_situation(situation):
    """Convert a SIRI situation into a simpler dictionary."""
    return {
        "progress": text_value(
            situation.get("Progress")
        ).lower(),
        "summary": (
            translated_text(situation.get("Summary"))
            or "Service disruption"
        ),
        "description": translated_text(
            situation.get("Description")
        ),
        "creation_time": text_value(
            situation.get("CreationTime")
        ),
        "validity_periods": parse_validity_periods(
            situation.get("ValidityPeriod")
        ),
        "situation_number": text_value(
            situation.get("SituationNumber")
        ),
    }


def disruption_sort_key(disruption):
    """Return the most recent known date for sorting."""
    start_times = [
        period["start_time"]
        for period in disruption["validity_periods"]
        if period["start_time"]
    ]

    if start_times:
        return max(start_times)

    return disruption["creation_time"]


def fetch_disruptions():
    """Return open and closed disruptions affecting Line 490."""
    response = requests.get(
        API_URL,
        params={"datasetId": DATASET_ID},
        headers={
            "Accept": "application/json",
            "ET-Client-Name": CLIENT_NAME,
            "User-Agent": f"{CLIENT_NAME}/1.0",
        },
        timeout=30,
    )

    response.raise_for_status()

    try:
        payload = response.json()
    except ValueError as error:
        raise RuntimeError(
            "Entur returned invalid JSON"
        ) from error

    if not isinstance(payload, Mapping):
        raise RuntimeError(
            "Entur returned an unexpected JSON structure"
        )

    open_disruptions = []
    closed_disruptions = []

    for situation in situation_elements(payload):
        affects = situation.get("Affects") or {}

        if not affects_line(affects):
            continue

        parsed = parse_situation(situation)

        if parsed["progress"] == "open":
            open_disruptions.append(parsed)

        elif parsed["progress"] == "closed":
            closed_disruptions.append(parsed)

    open_disruptions.sort(
        key=disruption_sort_key,
        reverse=True,
    )
    closed_disruptions.sort(
        key=disruption_sort_key,
        reverse=True,
    )

    return open_disruptions, closed_disruptions


def initialize_database():
    """Create the SQLite database and schema when needed."""
    with sqlite3.connect(DB_FILE) as connection:
        connection.executescript(DATABASE_SCHEMA)


def validity_bounds(disruption):
    """Return the earliest start and latest end time."""
    start_times = [
        period["start_time"]
        for period in disruption["validity_periods"]
        if period["start_time"]
    ]
    end_times = [
        period["end_time"]
        for period in disruption["validity_periods"]
        if period["end_time"]
    ]

    start_time = min(start_times) if start_times else None
    end_time = max(end_times) if end_times else None

    return start_time, end_time


def disruption_message(disruption):
    """Combine the disruption summary and description."""
    summary = disruption["summary"]
    description = disruption["description"]

    if description and description != summary:
        return f"{summary}\n{description}"

    return summary


def latest_recorded_status(connection, situation_id):
    """Return the most recently stored status for a situation."""
    row = connection.execute(
        """
        SELECT status
        FROM disruption_history
        WHERE situation_id = ?
        ORDER BY timestamp DESC
        LIMIT 1
        """,
        (situation_id,),
    ).fetchone()

    if row is None:
        return None

    return row[0]


def store_disruptions(disruptions):
    """Store disruptions whose latest recorded status has changed."""
    observed_at = (
        datetime.now(timezone.utc)
        .isoformat(timespec="milliseconds")
        .replace("+00:00", "Z")
    )
    inserted = 0

    with sqlite3.connect(DB_FILE) as connection:
        for disruption in disruptions:
            situation_id = disruption["situation_number"]
            status = disruption["progress"]

            if not situation_id:
                continue

            if latest_recorded_status(
                connection,
                situation_id,
            ) == status:
                continue

            start_time, end_time = validity_bounds(
                disruption
            )

            connection.execute(
                """
                INSERT INTO disruption_history (
                    situation_id,
                    status,
                    timestamp,
                    start_time,
                    end_time,
                    message
                )
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    situation_id,
                    status,
                    observed_at,
                    start_time,
                    end_time,
                    disruption_message(disruption),
                ),
            )
            inserted += 1

    return inserted


def print_validity_periods(periods):
    """Print all validity intervals for a disruption."""
    for index, period in enumerate(periods, start=1):
        start_time = period["start_time"]
        end_time = period["end_time"]

        if len(periods) == 1:
            prefix = "Validity"
        else:
            prefix = f"Validity {index}"

        if start_time and end_time:
            print(f"{prefix}: {start_time} – {end_time}")
        elif start_time:
            print(f"{prefix}: from {start_time}")
        elif end_time:
            print(f"{prefix}: until {end_time}")


def print_disruption(disruption):
    """Print one disruption returned by the API."""
    print(f"Summary: {disruption['summary']}")

    if disruption["description"]:
        print(
            f"Description: {disruption['description']}"
        )

    if disruption["creation_time"]:
        print(
            f"Created: {disruption['creation_time']}"
        )

    print_validity_periods(
        disruption["validity_periods"]
    )

    if disruption["situation_number"]:
        print(
            f"Situation: "
            f"{disruption['situation_number']}"
        )


def print_group(title, disruptions):
    """Print a group of API disruptions."""
    print(title)
    print("=" * len(title))

    if not disruptions:
        print("None")
        return

    for index, disruption in enumerate(disruptions):
        if index:
            print()

        print_disruption(disruption)


def run_check():
    """Fetch, store, and print current disruptions."""
    open_disruptions, closed_disruptions = fetch_disruptions()

    inserted = store_disruptions(
        open_disruptions + closed_disruptions
    )

    print_group("Open", open_disruptions)
    print()
    print_group("Closed", closed_disruptions)
    print()
    print(
        f"Database: inserted {inserted} new status "
        f"record(s) into {DB_FILE}"
    )

    if inserted > 0:
        return 2

    return 0


def fetch_log_records():
    """
    Return database records in reverse chronological order.

    An open record is omitted when the same situation has a closed
    record.
    """
    with sqlite3.connect(DB_FILE) as connection:
        return connection.execute(
            """
            SELECT
                history.situation_id,
                history.status,
                history.timestamp,
                history.start_time,
                history.end_time,
                history.message
            FROM disruption_history AS history
            WHERE
                history.status = 'closed'
                OR NOT EXISTS (
                    SELECT 1
                    FROM disruption_history AS closed
                    WHERE
                        closed.situation_id =
                            history.situation_id
                        AND closed.status = 'closed'
                )
            ORDER BY history.timestamp DESC
            """
        ).fetchall()


def print_log_record(record):
    """Print one record from the SQLite history."""
    (
        situation_id,
        status,
        timestamp,
        start_time,
        end_time,
        message,
    ) = record

    print(f"Situation: {situation_id}")
    print(f"Status: {status}")
    print(f"Recorded: {timestamp}")

    if start_time:
        print(f"Start: {start_time}")

    if end_time:
        print(f"End: {end_time}")

    print(f"Message: {message}")


def run_log():
    """Print the stored disruption history."""
    records = fetch_log_records()

    if not records:
        print("No stored disruptions.")
        return 0

    for index, record in enumerate(records):
        if index:
            print()

        print_log_record(record)

    return 0


def print_usage():
    """Print command-line usage information."""
    program = sys.argv[0]

    print(
        f"Usage: {program} check | log",
        file=sys.stderr,
    )


def main():
    """Run either the check or log command."""
    if len(sys.argv) != 2:
        print_usage()
        return 1

    command = sys.argv[1].lower()

    try:
        initialize_database()

        if command == "check":
            return run_check()

        if command == "log":
            return run_log()

        print_usage()
        return 1

    except (
        requests.RequestException,
        RuntimeError,
        sqlite3.Error,
    ) as error:
        print(
            f"Error: {error}",
            file=sys.stderr,
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
