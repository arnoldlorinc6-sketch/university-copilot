from neptun_session import authenticate
from neptun_api import get_upcoming_events


print("Logging into Neptun...")

session = authenticate()

print("Authentication successful.")

result = get_upcoming_events(session)

print()
print("Upcoming events:")

for event in result["events"]:
    print(
        f"- {event['name']} | "
        f"{event['start']} -> {event['end']}"
    )

print()
print(
    "Additional upcoming events:",
    result["additional_count"],
)

print(
    "Meetings to accept:",
    result["meetings_to_accept"],
)