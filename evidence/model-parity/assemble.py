"""Package four independent final JSON answers. No field-name or data repairs."""
import argparse
import json
from pathlib import Path

from replay import CASES, load


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('answers', type=Path, help='Directory with CASE/answer.txt for all four cases')
    parser.add_argument('output', type=Path, help='New JSON input to replay.py')
    args = parser.parse_args()
    documents = {case: load(args.answers / case / 'answer.txt') for case in CASES}
    bio = documents.pop('bioports')
    if not isinstance(bio, dict) or set(bio) != {'bioports', 'stencil'}:
        parser.error('The fourth response must contain exactly bioports and stencil')
    documents.update(bio)
    args.output.write_text(json.dumps(documents, ensure_ascii=False, indent=2, sort_keys=True) + '\n',
                           encoding='utf-8')


if __name__ == '__main__':
    main()
