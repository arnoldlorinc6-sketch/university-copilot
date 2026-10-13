from datetime import date, timedelta
from neptun_api import (
    get_calendar_events,
    get_student_trainings,
)
from neptun_session import authenticate, refresh_tokens


print("Logging into Neptun...")

session = authenticate()

print("Authentication successful.")

print("Refreshing tokens...")

session = refresh_tokens(session)

print("Refresh successful.")

trainings = get_student_trainings(session)

print()
print("Student trainings:")

for training in trainings:
    print()
    print("Name:", training["name"])
    print("Training ID:", training["training_id"])
    print("Active:", training["is_active"])

start_date = date.today()
end_date = start_date + timedelta(days=30)

print()
print("Requesting calendar events...")
print("Start date:", start_date)
print("End date:", end_date)

events = get_calendar_events(
    session,
    start_date=start_date,
    end_date=end_date,
)

print()
print("Calendar request successful.")
print("Number of events:", len(events))

print()
print("First five normalized events:")

for event in events[:5]:
    print()
    print("Event ID:", event["event_id"])
    print("Name:", event["name"])
    print("Start:", event["start"])
    print("End:", event["end"])
    print(
        "Interval type:",
        event["interval_type"],
    )
    print(
        "Event type ID:",
        event["event_type_id"],
    )