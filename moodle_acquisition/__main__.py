import argparse
import json
from dataclasses import asdict

from .auth import MoodleError
from .client import MoodleClient
from .download import download_file
from .errors import ResolutionError, ErrorCode


def main():
    parser = argparse.ArgumentParser(description="Inspect authenticated Moodle lecture resources.")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("courses")
    inspect = sub.add_parser("inspect")
    inspect.add_argument("course_id", type=int)
    lecture = sub.add_parser("lectures")
    lecture.add_argument("course_id", type=int)
    lecture.add_argument("--area", required=True, type=int, help="Zero-based candidate index from inspect")
    download = sub.add_parser("download")
    download.add_argument("course_id", type=int)
    download.add_argument("--area", required=True, type=int)
    download.add_argument("--lecture", required=True, type=int)
    download.add_argument("--resource", required=True, type=int)
    download.add_argument("--output", default="downloads")
    direct = sub.add_parser("kaltura-audio", help="Acquire MP3 from a stable Kaltura media page")
    direct.add_argument("page_url")
    direct.add_argument("--output", default="downloads", help="Audio output directory")
    bundle = sub.add_parser('bundle', help='Resolve a course/date and acquire a lecture bundle')
    course_group = bundle.add_mutually_exclusive_group(required=True)
    course_group.add_argument('--course-id', type=int)
    course_group.add_argument('--course', dest='query')
    bundle.add_argument('--date', dest='exact')
    bundle.add_argument('--from', dest='start')
    bundle.add_argument('--to', dest='end')
    bundle.add_argument('--area', type=int, default=None)
    bundle.add_argument('--output', default='downloads/bundles')
    bundle.add_argument('--resolve-only', action='store_true', help='Inspect deterministic selection without downloading')
    for command in (download, direct, bundle):
        command.add_argument("--visible", action="store_true", help="Show temporary Edge for Kaltura login/troubleshooting")
        command.add_argument("--timeout", type=int, default=180, help="Kaltura capture timeout in seconds")
        command.add_argument("--extraction-timeout", type=int, default=7200, help="FFmpeg timeout in seconds")
    args = parser.parse_args()
    client = None
    try:
        if args.command == 'bundle':
            from .lecture_resolver import date_range, resolve_lecture, lecture_summary
            from .bundle import create_bundle, identity
            date_range(args.exact, args.start, args.end)
            client = MoodleClient.connect()
            resolved = resolve_lecture(client, course_id=args.course_id, query=args.query,
                                       exact=args.exact, start=args.start, end=args.end, area_index=args.area)
            if args.resolve_only:
                result = {'course': asdict(resolved.course), 'lecture': lecture_summary(resolved.lecture),
                          'slides': identity(resolved.slides), 'recording': identity(resolved.recording)}
            else:
                result = {'bundle': str(create_bundle(client, resolved, args.output,
                                                      visible=args.visible, timeout_seconds=args.timeout,
                                                      extraction_timeout=args.extraction_timeout))}
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return
        if args.command == "kaltura-audio":
            from .kaltura import extract_entry_id
            from .models import Resource
            entry_id = extract_entry_id(args.page_url)
            item = Resource(entry_id, args.page_url, "kaltura", metadata={"entry_id": entry_id})
            print(json.dumps({"downloaded": str(kaltura_download(item, args))}, ensure_ascii=False))
            return
        client = MoodleClient.connect()
        if args.command == "courses":
            result = [asdict(c) for c in client.list_courses()]
        else:
            course, areas = client.inspect(args.course_id)
            if args.command == "inspect":
                result = {"course": asdict(course), "areas": [asdict(a) for a in areas]}
            else:
                if args.area < 0 or args.area >= len(areas):
                    raise MoodleError("Area index is out of range; run inspect first.")
                lectures = client.list_lectures(course, areas[args.area])
                if args.command == "lectures":
                    result = [asdict(l) for l in lectures]
                else:
                    if args.lecture < 0 or args.resource < 0:
                        raise MoodleError("Indices must be nonnegative.")
                    try:
                        item = lectures[args.lecture].resources[args.resource]
                    except IndexError:
                        raise MoodleError("Lecture/resource index is out of range.") from None
                    path = (kaltura_download(item, args) if item.kind == "kaltura"
                            else download_file(client.session, item.url, args.output))
                    result = {"downloaded": str(path)}
        print(json.dumps(result, ensure_ascii=False, indent=2))
    except ResolutionError as exc:
        parser.exit(1, json.dumps({'error': exc.as_dict()}, ensure_ascii=False) + '\n')
    except MoodleError as exc:
        if args.command == 'bundle':
            error = ResolutionError(ErrorCode.RESOURCE_RESOLUTION_FAILED, 'Moodle authentication or discovery failed.')
            parser.exit(1, json.dumps({'error': error.as_dict()}) + '\n')
        parser.exit(1, f"Error: {exc}\n")
    finally:
        if client:
            client.close()


def kaltura_download(item, args):
    from pathlib import Path
    from .kaltura import acquire_kaltura_audio, extract_entry_id
    entry_id = extract_entry_id(item.url)
    return acquire_kaltura_audio(item, Path(args.output) / f"{entry_id}.mp3",
                                 visible=args.visible, timeout_seconds=args.timeout,
                                 extraction_timeout=args.extraction_timeout)


if __name__ == "__main__":
    main()
