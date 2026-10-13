from neptun_session import BASE_URL, authenticate, refresh_tokens


print("Logging into Neptun...")

session = authenticate()

print("Authentication successful.")

print("Refreshing tokens...")

session = refresh_tokens(session)

print("Refresh successful.")


endpoints = {
    "Unread messages": "/Message/GetUnreadedMessagesCount",
    "User info": "/UserInfo",
    "Upcoming events": "/Dashboard/GetUpcomingEvents",
}


for label, endpoint in endpoints.items():
    url = BASE_URL + endpoint

    response = session.get(
        url,
        timeout=15,
    )

    print()
    print("=" * 60)
    print(label)
    print("HTTP status:", response.status_code)
    print("Response:")
    print(response.text)