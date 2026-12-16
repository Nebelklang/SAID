import pytest

from said.text.protection import compare, mask, parity_survey, tokens, unmask


def test_masks_and_unknown_or_repeated_sentinels():
    source = '<icon(Fire)> Fire<br>{0}</>'
    assert [t.text for t in tokens(source, 'unreal')] == ['<icon(Fire)>', '<br>', '{0}', '</>']
    masked, kept = mask(source, 'unreal')
    assert unmask(masked, kept) == source
    assert not compare(source, masked, 'unreal')['ok']
    for invalid in ('⟦9⟧', '⟦0⟧⟦0⟧'):
        with pytest.raises(ValueError):
            unmask(invalid, kept)
    masked, kept = mask(source, 'unreal', hard_only=True)
    assert '<br>' in masked and '</>' in masked
    assert unmask(masked, kept) == source


@pytest.mark.parametrize('token', ['{0}', '<icon(Fire)>', '<object(1)>', '%1$s'])
def test_hard_token_mutations(token):
    assert compare(token + ' Word', 'Word')['hard_missing'] == [token]
    assert compare('Word', token + ' Word')['hard_extra'] == [token]


@pytest.mark.parametrize('source,target', [
    ('A<br>B', 'A B'), ('<b>Word</b>', '<i>Text</i>'),
    ('A<pb(2.70)>B', 'AB<pb(1.9)>'), ('<i(on)>Word<i(off)>', 'Text'),
])
def test_soft_tokens_can_change(source, target):
    result = compare(source, target, 'unreal')
    assert result['ok'] and result['warnings']


@pytest.mark.parametrize('source,target', [
    ('<b>Word</b>', 'Word</b>'), ('Word', '<u>Word'),
    ('<color=#fff>Word</color>', '<color=#fff>Word</size>'),
    ('<b>x</b><i>', '<b>x<i>'),
])
def test_style_balance(source, target):
    assert not compare(source, target)['ok']


def test_unreal_bare_color_and_independent_style_families():
    assert compare('<i(on)>a<i(off)>', '<i(on)><color(#ffff00)>b<i(off)><color>', 'unreal')['ok']
    assert not compare('<i(on)>a<i(off)>', '<i(on)><color(#ffff00)>b<color>', 'unreal')['ok']
    assert compare('<i>x', '<i>Word')['ok']
    assert compare('<b>x</b>', '<b><b>Word</b></b>')['ok']


@pytest.mark.parametrize('profile', ['unity', 'generic'])
@pytest.mark.parametrize('token', ['{0:N2}', '{0,-10}', '{0,5:C}', '{name:format}'])
def test_composite_format_mutations(profile, token):
    assert [t.text for t in tokens(token, profile)] == [token]
    assert compare(token, token, profile)['ok']
    assert not compare(token, '', profile)['ok']
    assert not compare(token, token.replace('}', 'X}'), profile)['ok']


@pytest.mark.parametrize('modifier', ['plural', 'gender', 'hpp', 'ordinal'])
def test_modifier_arguments_remain_required(modifier):
    assert compare('{Count}|' + modifier + '(one=Item,other=Items)', '{Count} items', 'unreal')['ok']
    source = '{n}|' + modifier + '(one={a},other={b})'
    assert set(compare(source, '{n}', 'unreal')['hard_missing']) == {'{a}', '{b}'}
    assert compare(source, '{b} {n} {a}', 'unreal')['ok']


def test_printf_order_and_mixed_numbering():
    assert not compare('%s %d', '%d %s', 'printf')['ok']
    assert compare('%1$s %2$d', '%2$d %1$s', 'printf')['ok']
    assert not compare('%s %1$d', '%s %1$d', 'printf')['ok']
    assert tokens('50 % complete', 'unreal') == []


def test_survey_and_empty_strings():
    result = parity_survey([('Hi', 'Hello<br>'), ('{0}', 'Word'), ('Hi', '')], 'unreal')
    assert {key: result[key] for key in ('ok', 'errors', 'warnings', 'hard_errors', 'empty')} == {
        'ok': 1, 'errors': 2, 'warnings': 1, 'hard_errors': 1, 'empty': 1}
    assert compare('', '')['ok']
    assert not compare(' ', '')['ok']


def test_unknown_locale_has_no_borrowed_syllable_estimate():
    from said.text.metrics import syllable_count, syllable_ratio
    assert syllable_count('Radio', 'de-DE') is not None
    assert syllable_ratio('Radio', 'Radio', 'de-DE', 'de-AT') == 1
    assert syllable_count('Radio', 'en') is None
    assert syllable_ratio('Radio', 'Radio', 'en', 'de') is None
