from datetime import date, datetime, time

from neptun_session import BASE_URL


def get_upcoming_events(session):
    url = BASE_URL + "/Dashboard/GetUpcomingEvents"

    response = session.get(
        url,
        timeout=15,
    )

    if response.status_code != 200:
        raise RuntimeError(
            f"GetUpcomingEvents failed with HTTP "
            f"{response.status_code}: {response.text}"
        )

    result = response.json()
    data = result.get("data", {})

    raw_events = data.get("gridData", [])
    additional_data = data.get("additionalData", {})

    events = []

    for item in raw_events:
        events.append(
            {
                "event_id": item.get("eventId"),
                "name": item.get("name"),
                "start": _parse_datetime(item.get("startDate")),
                "end": _parse_datetime(item.get("endDate")),
                "type": item.get("type"),
                "link": item.get("link"),
                "online": item.get("online"),
            }
        )

    return {
        "events": events,
        "additional_count": additional_data.get(
            "additionalUpComingEventsCount", 0
        ),
        "meetings_to_accept": additional_data.get(
            "meetingsCountToBeAccepted", 0
        ),
    }
    
def get_student_trainings(session):
    url = BASE_URL + "/Calendar/GetStudentTrainings"

    response = session.get(
        url,
        timeout=15,
    )

    if response.status_code != 200:
        raise RuntimeError(
            f"GetStudentTrainings failed with HTTP "
            f"{response.status_code}: {response.text}"
        )

    result = response.json()
    raw_trainings = result.get("data", [])

    trainings = []

    for item in raw_trainings:
        trainings.append(
            {
                "training_id": item.get("studentTrainingId"),
                "name": item.get("studentTrainingName"),
                "is_active": item.get(
                    "actualStudentTraining",
                    False,
                ),
            }
        )

    return trainings

def get_calendar_events(
    session,
    start_date,
    end_date,
    student_training_ids=None,
    include_classes=True,
    include_exams=True,
    include_periods=True,
    include_final_exams=True,
    include_tasks=True,
    include_online_meetings=True,
    include_other_events=True,
):
    if student_training_ids is None:
        trainings = get_student_trainings(session)

        student_training_ids = [
            training["training_id"]
            for training in trainings
            if training["is_active"]
        ]

    if not student_training_ids:
        raise RuntimeError(
            "No active student training was found."
        )

    params = [
        (
            "startDate",
            _format_calendar_boundary(
                start_date,
                is_end=False,
            ),
        ),
        (
            "endDate",
            _format_calendar_boundary(
                end_date,
                is_end=True,
            ),
        ),
    ]

    for index, training_id in enumerate(
        student_training_ids
    ):
        params.append(
            (
                f"studentTrainingIds[{index}]",
                training_id,
            )
        )

    params.extend(
        [
            (
                "isClassesVisible",
                _format_bool(include_classes),
            ),
            (
                "isExamsVisible",
                _format_bool(include_exams),
            ),
            (
                "isFinalExamsVisible",
                _format_bool(include_final_exams),
            ),
            (
                "isOnlineMeetingsVisible",
                _format_bool(
                    include_online_meetings
                ),
            ),
            (
                "isOtherEventsVisible",
                _format_bool(include_other_events),
            ),
            (
                "isPeriodsVisible",
                _format_bool(include_periods),
            ),
            (
                "isTasksVisible",
                _format_bool(include_tasks),
            ),
        ]
    )

    url = BASE_URL + "/Calendar/GetCalendarEvents"

    response = session.get(
        url,
        params=params,
        timeout=15,
    )

    if response.status_code != 200:
        raise RuntimeError(
            f"GetCalendarEvents failed with HTTP "
            f"{response.status_code}: {response.text}"
        )

    result = response.json()

    raw_events = result.get("data", [])

    events = []

    for item in raw_events:
        events.append(
            _normalize_calendar_event(item)
        )   

    return events

def _normalize_calendar_event(item):
    event_id = (
        item.get("eventId")
        or item.get("periodId")
        or item.get("examId")
        or item.get("taskId")
    )

    name = (
        item.get("name")
        or item.get("title")
    )

    return {
        "event_id": event_id,
        "name": name,
        "start": _parse_datetime(
            item.get("startDate")
        ),
        "end": _parse_datetime(
            item.get("endDate")
        ),
        "event_type_id": item.get(
            "eventTypeId"
        ),
        "interval_type": item.get(
            "intervalType"
        ),
        "term": item.get("term"),
        "training_id": item.get(
            "studentTrainingId"
        ),
        "from_other_training": item.get(
            "fromOtherTraining"
        ),
        "raw": item,
    }

def _format_calendar_boundary(value, is_end):
    if isinstance(value, datetime):
        result = value

    elif isinstance(value, date):
        if is_end:
            boundary_time = time(
                23,
                59,
                59,
                999000,
            )
        else:
            boundary_time = time.min

        result = datetime.combine(
            value,
            boundary_time,
        )

    else:
        raise TypeError(
            "Calendar boundaries must be "
            "date or datetime objects."
        )

    return result.isoformat(
        timespec="milliseconds"
    )


def _format_bool(value):
    if value:
        return "true"

    return "false"

def _parse_datetime(value):
    if not value:
        return None

    return datetime.fromisoformat(value)