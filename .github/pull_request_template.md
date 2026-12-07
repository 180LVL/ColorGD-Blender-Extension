## What does this change?

## How was it tested?
- [ ] `python -m pytest tests/unit -q`
- [ ] Background test (`tests/blender/background_io_test.py`) if media / export code changed
- [ ] GPU parity (`tests/blender/run_gpu_tests.py`) if shaders or the grading pipeline changed
- [ ] GUI test (`tests/blender/gui_studio_test.py`) if the UI changed

## Checklist
- [ ] Source files and Blender's colour management are never modified
- [ ] New UI strings are in `colorgd/i18n.py` (Turkish) where it makes sense
- [ ] The manual / release notes describe the change and any limitation honestly
