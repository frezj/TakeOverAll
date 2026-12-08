import csv
import io

import pytest

import Takeoverall
from pbi_client import API_URL, ConfigError

WS = f'{API_URL}/groups'
ME = 'me@example.com'


@pytest.fixture
def env(monkeypatch, client):
    for name in ('PBI_CLIENT_SECRET', 'PBI_CLIENT_ID', 'PBI_WORKSPACE_IDS'):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv('PBI_TENANT_ID', 'tenant')
    monkeypatch.setenv('PBI_USERNAME', ME)
    monkeypatch.setenv('PBI_PASSWORD', 'secret')
    # Not a console, so no confirmation and no Enter pause
    monkeypatch.setattr('sys.stdin', io.StringIO())
    monkeypatch.setattr(Takeoverall, 'connect', lambda: client)


def workspaces(api, *items):
    api.get(WS, json={'value': list(items)})


def wsp(workspace_id, name):
    return {'id': workspace_id, 'name': name}


def datasets(api, workspace_id, *items, status=200):
    api.get(f'{WS}/{workspace_id}/datasets', status=status, json={'value': list(items)})


def ds(dataset_id, name, owner, gateway=None):
    item = {'id': dataset_id, 'name': name, 'configuredBy': owner}
    if gateway is not None:
        item['isOnPremGatewayRequired'] = gateway
    return item


def takeover(api, workspace_id, dataset_id, status=200):
    api.post(f'{WS}/{workspace_id}/datasets/{dataset_id}/Default.TakeOver', status=status)


def posted(api):
    return [c.request.url for c in api.calls if c.request.method == 'POST']


# select_workspaces

ALL = [wsp('A1', 'Sales'), wsp('B2', 'Finance'), wsp('C3', 'HR')]


def test_select_all_without_filter():
    assert Takeoverall.select_workspaces(ALL, []) == ALL


def test_select_by_id_or_name_case_insensitive():
    selected = Takeoverall.select_workspaces(ALL, ['finance', 'a1', 'Sales'])
    assert selected == [wsp('B2', 'Finance'), wsp('A1', 'Sales')]


def test_select_unknown_workspace_is_config_error():
    with pytest.raises(ConfigError, match='Marketing'):
        Takeoverall.select_workspaces(ALL, ['Sales', 'Marketing'])


def test_workspace_filter_from_env_and_args():
    args = Takeoverall.parse_args([])
    assert Takeoverall.workspace_filter(args, {'PBI_WORKSPACE_IDS': 'A1, Finance,'}) == ['A1', 'Finance']
    args = Takeoverall.parse_args(['--workspace', 'HR'])
    assert Takeoverall.workspace_filter(args, {'PBI_WORKSPACE_IDS': 'A1'}) == ['HR']


# plan_takeovers

def test_plan_filters_by_owner_and_skips_own(api, client):
    datasets(api, 'A1', ds('d1', 'Sales', 'Old.User@example.com', gateway=True),
             ds('d2', 'Budget', 'other@example.com'), ds('d3', 'Mine', 'ME@example.com'),
             ds('d4', 'Mine too', ME))
    rows = Takeoverall.plan_takeovers(client, [wsp('A1', 'Sales')], owners=['old.user@example.com', ME], me=ME)
    assert [(r['dataset'], r['result']) for r in rows] == [
        ('Sales', 'planned'), ('Mine', 'skipped_own'), ('Mine too', 'skipped_own')]
    assert rows[0]['gateway'] == 'yes'
    assert rows[1]['gateway'] == ''


def test_plan_keeps_going_after_workspace_error(api, client, capsys):
    datasets(api, 'A1', status=403)
    datasets(api, 'B2', ds('d1', 'Budget', None))
    rows = Takeoverall.plan_takeovers(client, ALL[:2])
    assert [(r['workspace'], r['dataset'], r['result']) for r in rows] == [
        ('Sales', '', 'failed'), ('Finance', 'Budget', 'planned')]
    assert 'HTTP 403' in rows[0]['error']
    assert rows[1]['previous_owner'] == ''


# main

def test_dry_run_changes_nothing(api, env, capsys, tmp_path):
    workspaces(api, *ALL[:2])
    datasets(api, 'A1', ds('d1', 'Sales', 'old@example.com'))
    datasets(api, 'B2', ds('d2', 'Budget', ME))
    report = tmp_path / 'report.csv'
    assert Takeoverall.main(['--dry-run', '--report', str(report)]) == 0
    assert posted(api) == []
    out = capsys.readouterr().out
    assert 'Workspace "Sales": dataset "Sales", owner: old@example.com' in out
    assert 'taken_over: 0, would_take_over: 1, skipped_own: 1, cancelled: 0, failed: 0' in out
    with open(report, encoding='utf-8-sig', newline='') as f:
        rows = list(csv.DictReader(f))
    assert [(r['dataset'], r['result']) for r in rows] == [('Sales', 'would_take_over'), ('Budget', 'skipped_own')]


def test_takes_over_selected_and_reports_failures(api, env, capsys):
    workspaces(api, *ALL)
    datasets(api, 'B2', ds('d1', 'Budget', 'old@example.com'), ds('d2', 'Forecast', 'old@example.com'),
             ds('d3', 'Plan', 'other@example.com'))
    datasets(api, 'C3', ds('d4', 'Headcount', 'old@example.com'))
    takeover(api, 'B2', 'd1')
    takeover(api, 'B2', 'd2', status=401)
    takeover(api, 'C3', 'd4')
    code = Takeoverall.main(['--workspace', 'Finance', '--workspace', 'C3', '--owner', 'old@example.com'])
    assert code == 1
    assert posted(api) == [f'{WS}/B2/datasets/d1/Default.TakeOver', f'{WS}/B2/datasets/d2/Default.TakeOver',
                           f'{WS}/C3/datasets/d4/Default.TakeOver']
    out = capsys.readouterr().out
    assert 'taken_over: 2, would_take_over: 0, skipped_own: 0, cancelled: 0, failed: 1' in out
    assert 'failed: workspace "Finance" dataset "Forecast"' in out
    assert 'Re-enter data source credentials' in out


def test_console_asks_before_takeover(api, env, monkeypatch, capsys):
    workspaces(api, ALL[0])
    datasets(api, 'A1', ds('d1', 'Sales', 'old@example.com'))
    monkeypatch.setattr(Takeoverall, 'is_interactive', lambda: True)
    monkeypatch.setattr('builtins.input', lambda prompt: 'n')
    assert Takeoverall.main([]) == 0
    assert posted(api) == []
    assert 'Cancelled, nothing changed.' in capsys.readouterr().out


def test_console_confirmed_or_yes_flag(api, env, monkeypatch):
    workspaces(api, ALL[0])
    datasets(api, 'A1', ds('d1', 'Sales', 'old@example.com'))
    takeover(api, 'A1', 'd1')
    monkeypatch.setattr(Takeoverall, 'is_interactive', lambda: True)
    prompts = []
    monkeypatch.setattr('builtins.input', lambda prompt: prompts.append(prompt) or 'y')
    assert Takeoverall.main([]) == 0
    assert len(prompts) == 1 and 'Take over 1 dataset(s)?' in prompts[0]
    assert posted(api) == [f'{WS}/A1/datasets/d1/Default.TakeOver']


def test_yes_flag_skips_question(api, env, monkeypatch):
    workspaces(api, ALL[0])
    datasets(api, 'A1', ds('d1', 'Sales', 'old@example.com'))
    takeover(api, 'A1', 'd1')
    monkeypatch.setattr(Takeoverall, 'is_interactive', lambda: True)
    monkeypatch.setattr('builtins.input', lambda prompt: pytest.fail('asked for input'))
    assert Takeoverall.main(['--yes']) == 0


# run

def test_run_unknown_workspace_exits_2_before_any_change(api, env, capsys):
    workspaces(api, *ALL)
    assert Takeoverall.run(['--workspace', 'Marketing']) == 2
    assert posted(api) == []
    assert 'Config error: Workspace not found or no access: Marketing' in capsys.readouterr().out


def test_run_missing_config_exits_2(env, monkeypatch, capsys):
    monkeypatch.delenv('PBI_PASSWORD')
    assert Takeoverall.run([]) == 2
    assert 'Missing environment variables: PBI_PASSWORD' in capsys.readouterr().out


def test_run_pauses_only_in_console(api, env, monkeypatch):
    workspaces(api)
    prompts = []
    monkeypatch.setattr('builtins.input', lambda prompt: prompts.append(prompt) or '')
    assert Takeoverall.run([]) == 0
    assert prompts == []
    workspaces(api)
    monkeypatch.setattr(Takeoverall, 'is_interactive', lambda: True)
    assert Takeoverall.run([]) == 0
    assert prompts == ['Press Enter to exit...']
