"""Opt-in, bounded paid reasoning checks; never part of offline test discovery."""
import os
from pathlib import Path


def main():
    if os.getenv('UNIVERSITY_COPILOT_RUN_LIVE_REASONING') != '1':
        raise SystemExit('Set UNIVERSITY_COPILOT_RUN_LIVE_REASONING=1 to opt in to a paid request.')
    from companion.backend_reasoning import backend_reasoning_for_development
    from ai_contracts.reasoning import task_spec
    from lecture_note_pipeline.errors import ReasoningProviderError
    adapter = backend_reasoning_for_development()
    visual = os.getenv('UNIVERSITY_COPILOT_LIVE_REASONING_VISUAL') == '1'
    segment = {'segment_id': 'smoke_1', 'start_s': 0.0, 'end_s': 5.0,
               'text': 'A reakció sebességét a hőmérséklet befolyásolja.'}
    if visual:
        path = Path(os.environ.get('UNIVERSITY_COPILOT_LIVE_REASONING_IMAGE', ''))
        if not path.is_file():
            raise SystemExit('Set UNIVERSITY_COPILOT_LIVE_REASONING_IMAGE to a tiny disposable PNG/JPEG.')
        task = 'visual_alignment_fallback'
        payload = {'candidate_slide': {'slide_number': 1, 'extracted_text': 'Reakciósebesség és hőmérséklet'},
                   'unresolved_transcript': [segment], 'previous_alignment': None,
                   'next_alignment': None, 'question': 'Does this transcript belong to this slide?'}
    else:
        task = 'lecture_alignment'
        payload = {'slides': [{'slide_number': 1, 'text': 'Reakciósebesség és hőmérséklet', 'status': 'ok'}],
                   'transcript': [segment]}
    spec = task_spec(task)
    expected_model = os.getenv('UNIVERSITY_COPILOT_LIVE_REASONING_EXPECTED_MODEL', 'gpt-5.6-sol')
    kwargs = dict(model=expected_model, effort='medium', instructions=spec.instructions,
                  payload=payload, schema_name=task, schema=spec.result_model.model_json_schema(),
                  result_model=spec.result_model, error_type=ReasoningProviderError)
    try:
        _, usage = (adapter.request_visual(image_path=path, **kwargs) if visual else adapter.request(**kwargs))
        print('Live Phase 5B reasoning completed; structured content is not printed.')
        print('Job:', usage['backend_job_id'])
    finally:
        adapter.close()


if __name__ == '__main__':
    main()
