import argparse
from dataclasses import replace
import sys

from dotenv import load_dotenv

from .annotation import annotate_pdf
from .config import load_config
from .errors import PipelineError
from .pipeline import LectureNotePipeline, RunOptions
from .chatgpt_auth import ChatGPTPlanAuth


def parser():
    root = argparse.ArgumentParser(prog="lecture_note_pipeline",
        description="Create evidence-linked lecture notes from a PDF and local audio files.")
    commands = root.add_subparsers(dest="command", required=True)
    run = commands.add_parser("run", help="run or resume all pipeline stages")
    run.add_argument("--slides", required=True, help="lecture slides PDF")
    run.add_argument("--audio", required=True, nargs="+", help="chronological local audio files")
    run.add_argument("--out", required=True, help="output directory")
    run.add_argument("--config", help="optional TOML configuration")
    run.add_argument("--reasoning-provider", choices=("chatgpt_plan", "openai_api"),
                     help="Sol provider (default: chatgpt_plan)")
    run.add_argument("--reasoning-model", help="available Sol model slug")
    run.add_argument("--allow-paid-api-fallback", action="store_true",
                     help="explicitly allow paid OpenAI API reasoning if ChatGPT-plan inference fails")
    run.add_argument("--force-transcribe", action="store_true")
    run.add_argument("--force-align", action="store_true")
    run.add_argument("--force-notes", action="store_true")
    run.add_argument("--force-all", action="store_true")
    annotate = commands.add_parser("annotate", help="append deterministic lecture-note columns to a PDF")
    annotate.add_argument("--slides", required=True, help="original clean lecture PDF")
    annotate.add_argument("--notes", required=True, help="validated notes.json")
    annotate.add_argument("--out", required=True, help="lecture output directory")
    annotate.add_argument("--config", help="optional TOML configuration")
    commands.add_parser("authenticate", help="sign in once for persistent ChatGPT-plan reasoning")
    commands.add_parser("clear-auth", help="clear locally stored ChatGPT-plan credentials")
    return root


def main(argv=None):
    args = parser().parse_args(argv)
    load_dotenv()
    try:
        if args.command == "authenticate":
            ChatGPTPlanAuth().authenticate()
            print("ChatGPT-plan authentication is ready.")
            return 0
        if args.command == "clear-auth":
            ChatGPTPlanAuth().clear()
            print("ChatGPT-plan credentials were cleared.")
            return 0
        config = load_config(args.config)
        if args.command == "annotate":
            annotate_pdf(args.slides, args.notes, args.out, config.annotation)
            print(f"Annotated lecture PDF is ready in {args.out}")
            return 0
        provider = args.reasoning_provider or config.reasoning.provider
        if args.reasoning_provider or args.allow_paid_api_fallback:
            print('Provider and paid fallback selection now comes from AI settings; '
                  'legacy CLI selectors do not override consent.', file=sys.stderr)
        model = args.reasoning_model or config.reasoning.model
        reasoning = replace(config.reasoning, provider=provider, model=model,
            allow_api_fallback=(config.reasoning.allow_api_fallback or args.allow_paid_api_fallback))
        config = replace(config, reasoning=reasoning,
            alignment=replace(config.alignment, model=model),
            visual_alignment=replace(config.visual_alignment, model=model),
            notes=replace(config.notes, model=model))
        options = RunOptions(args.force_transcribe, args.force_align, args.force_notes, args.force_all)
        LectureNotePipeline(config).run(args.slides, args.audio, args.out, options)
        print(f"Lecture-note artifacts are ready in {args.out}")
        return 0
    except PipelineError as error:
        print(f"Lecture-note pipeline failed: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
