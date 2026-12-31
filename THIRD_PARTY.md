# Provenance

This standalone service uses selected material from [CheckIt](https://github.com/chemyibinjiang/checkit), distributed under the [MIT + NO CLAUDE License](LICENSE). Paths below are relative to the upstream skills/checkit directory. The Git blob IDs identify the exact text used here after normalizing line endings.

| Upstream file | Git blob | Local destination |
| --- | --- | --- |
| SKILL.md | 9ee80301240c60b84dcd4c43a163c2374e4586f0 | checkit_server/skill/SKILL.md |
| scripts/duplicates.py | a157c72f0b6313ce979a1ff60e8ecd4ad9fb2236 | checkit_server/skill/duplicates.py |
| scripts/record_inputs.py | 73522105b15289d8fbe284cd4c5f578733463a6f | checkit_server/skill/record_inputs.py |

The service reads two editorial sections of the guide and runs the whole-row duplicate check on CSV/TSV tables, including tables inside accepted ZIP files. The guide also references optional tools in the upstream agent package. Those tools are outside this distribution.

Dependencies installed from PyPI and the Python container image retain their respective licenses. See requirements.txt and the installed distribution metadata for package versions and license files.
