"""The stats site's golden parity files still match the Python maths.

site/src/lib/stats is a TypeScript port of trends, insights, stack_insights
and position_insights. site/parity/generate.py runs the Python over fixed
fixtures and writes the answers to site/src/lib/stats/golden, and the site's
parity test asserts the TypeScript returns the same numbers.

This test closes the loop from the Python side: it regenerates the golden
output in memory and compares it with the committed files. Changing the
Python maths without regenerating (and so without updating the TypeScript)
fails here.
"""

import importlib.util
import json
import math
import os

import pytest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))
GENERATOR = os.path.join(ROOT, 'site', 'parity', 'generate.py')
GOLDEN_DIR = os.path.join(ROOT, 'site', 'src', 'lib', 'stats', 'golden')

HOW_TO_FIX = (
    'The Python stats maths (or the parity fixtures) changed. Run '
    '`python3 site/parity/generate.py` from the repository root, then update '
    'the TypeScript port in site/src/lib/stats until `pnpm exec vitest run` '
    'passes in site/, and commit the regenerated golden files with it.'
)

# Floats may differ in their last digits between platforms' maths libraries;
# everything else (and every count) must be identical.
RELATIVE_TOLERANCE = 1e-9
ABSOLUTE_TOLERANCE = 1e-12


def load_generator():
    spec = importlib.util.spec_from_file_location('site_parity_generate', GENERATOR)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def difference(committed, regenerated, path='$'):
    """Where two JSON values first differ, as text, or None when they match."""
    if isinstance(committed, float) and isinstance(regenerated, float):
        if math.isclose(committed, regenerated, rel_tol=RELATIVE_TOLERANCE,
                        abs_tol=ABSOLUTE_TOLERANCE):
            return None
        return '%s: committed %r, regenerated %r' % (path, committed, regenerated)
    if type(committed) is not type(regenerated):
        return '%s: committed %r, regenerated %r' % (path, committed, regenerated)
    if isinstance(committed, dict):
        if list(committed) != list(regenerated):
            return '%s: committed keys %r, regenerated keys %r' % (
                path, list(committed), list(regenerated))
        for key in committed:
            found = difference(committed[key], regenerated[key], '%s.%s' % (path, key))
            if found:
                return found
        return None
    if isinstance(committed, list):
        if len(committed) != len(regenerated):
            return '%s: committed %d items, regenerated %d' % (
                path, len(committed), len(regenerated))
        for index, (old, new) in enumerate(zip(committed, regenerated)):
            found = difference(old, new, '%s[%d]' % (path, index))
            if found:
                return found
        return None
    if committed != regenerated:
        return '%s: committed %r, regenerated %r' % (path, committed, regenerated)
    return None


@pytest.fixture(scope='module')
def regenerated():
    generator = load_generator()
    # Through the generator's own writer and back, so tuples and key types
    # look exactly as they do in the committed files.
    return {name: json.loads(generator.dumps(content))
            for name, content in generator.build().items()}


def committed_names():
    return sorted(name for name in os.listdir(GOLDEN_DIR) if name.endswith('.json'))


def test_the_golden_directory_holds_exactly_the_generated_files(regenerated):
    assert committed_names() == sorted(regenerated), HOW_TO_FIX


def test_committed_golden_files_match_the_python_maths(regenerated):
    assert regenerated, 'the generator produced no golden files'
    for name in sorted(regenerated):
        path = os.path.join(GOLDEN_DIR, name)
        assert os.path.exists(path), '%s is missing. %s' % (name, HOW_TO_FIX)
        with open(path, encoding='utf-8') as handle:
            committed = json.load(handle)
        found = difference(committed, regenerated[name])
        assert found is None, '%s is out of date at %s. %s' % (name, found, HOW_TO_FIX)


def test_every_golden_file_carries_cases(regenerated):
    for name, content in regenerated.items():
        if name == 'data.json':
            assert content['rows'] and content['facts']
        else:
            assert content['cases'], '%s has no cases' % name


def test_generation_leaves_the_maths_modules_untouched():
    # The generator pins insights' float sums while it runs; nothing of that
    # may leak into the modules the rest of the suite imports.
    import insights
    import position_insights
    import positions

    load_generator().build()
    assert 'sum' not in vars(insights)
    assert position_insights.RULES_VERSION == positions.RULES_VERSION


def test_difference_reports_drift():
    assert difference({'a': [1, 2.0]}, {'a': [1, 2.0 + 1e-13]}) is None
    assert difference({'a': [1, 2.0]}, {'a': [1, 2.001]}) == '$.a[1]: committed 2.0, regenerated 2.001'
    assert difference({'a': 1}, {'a': 1.0}) is not None
    assert difference({'a': 1}, {'a': True}) is not None
    assert difference({'a': 1}, {'a': 1, 'b': 2}) is not None
    assert difference([1], [1, 2]) is not None
    assert difference('x', 'y') is not None
    assert difference(None, None) is None
