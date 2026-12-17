"""Explain only an allowlisted, server-generated benchmark summary via AI Hub."""
from __future__ import annotations

import json
import math
import os

import httpx

import live_agent

_VARIANTS = ('mcp', 'utcp', 'hybrid')
_SYSTEM = (
    'Erkläre auf Deutsch, wie die übergebenen Messwerte entstehen und was sie '
    'aussagen. Unterscheide Messwerte, mögliche Einflüsse und Unsicherheit. '
    'Benenne Fehlschläge und Stichprobengröße. Behaupte keine Ursachen oder '
    'pauschale Überlegenheit eines Protokolls; erfinde keine Messwerte.'
)
_METHOD = (
    'Verglichen wird ausschließlich ein lesender github_get_repo-Aufruf. '
    'Je Wiederholung werden MCP, UTCP und Hybrid mit deterministisch gemischter '
    'Reihenfolge und frischen Adaptern ausgeführt. Semantischer Erfolg setzt '
    'einen erfolgreichen Aufruf und ein Ergebnisobjekt voraus, dessen full_name '
    'dem konfigurierten Repositorynamen ohne Beachtung der Groß-/Kleinschreibung '
    'entspricht. Die Erfolgsrate ist Erfolge geteilt durch alle Versuche; '
    'expected_path_count zählt Versuche auf dem Sollpfad, unabhängig vom Erfolg. '
    'Der Sollpfad ist MCP für MCP, UTCP für UTCP und UTCP für Hybrid; Hybrid '
    'kann bei Nichtverfügbarkeit von UTCP auf MCP ausweichen. '
    'invoke_ms misst mit monotoner Uhr den Orchestrator-Aufruf ohne Discovery; '
    'total_ms enthält Discovery und Aufruf, wird hier aber nicht übermittelt. '
    'Latenz-Median und p95 verwenden nur semantisch erfolgreiche Versuche mit '
    'vorliegender Aufrufmessung; Fehlschläge zählen dennoch zur Erfolgsrate. '
    'Der Median ist der mittlere Wert sortierter Messungen, bei gerader Anzahl '
    'das Mittel der beiden mittleren Werte; p95 wird linear zwischen sortierten '
    'Messungen interpoliert. Kleine Stichproben erlauben keine belastbare '
    'Schätzung seltener Latenzen. In dieser Implementierung startet MCP bei '
    'Discovery und erneut beim Aufruf jeweils einen stdio-Prozess; die '
    'Aufrufzeit enthält daher auch Prozessstart und Initialisierung. Netzwerk '
    'und implementierungsspezifische Adapter- und Startup-Kosten können '
    'Messwerte beeinflussen. Kein LLM, keine Schreibvorgänge, Lasttests oder '
    'Sicherheitszertifizierung im Benchmark.'
)


class ExplanationError(Exception):
    """Safe, fixed error category; no provider details are exposed."""


def _count(value, maximum):
    if type(value) is not int or not 0 <= value <= maximum:
        raise ExplanationError('invalid_report')
    return value


def _latency(value):
    if value is None:
        return None
    if type(value) not in (int, float) or not math.isfinite(value) or not 0 <= value <= 1e9:
        raise ExplanationError('invalid_report')
    return value


def allowed_data(report):
    """Use numeric summary fields only; never copy free text or metadata."""
    try:
        repetitions = _count(report['method']['repetitions_per_variant'], 20)
        if repetitions < 1:
            raise ExplanationError('invalid_report')
        summary = {}
        for variant in _VARIANTS:
            source = report['summary'][variant]
            trials = _count(source['trials'], 20)
            successes = _count(source['semantic_successes'], trials)
            expected = _count(source['expected_path_count'], trials)
            samples = _count(source['invoke_ms']['samples'], successes)
            median = _latency(source['invoke_ms']['median'])
            p95 = _latency(source['invoke_ms']['p95'])
            if (trials != repetitions or
                    (samples == 0 and (median is not None or p95 is not None)) or
                    (samples > 0 and (median is None or p95 is None))):
                raise ExplanationError('invalid_report')
            summary[variant] = {'trials': trials, 'semantic_successes': successes,
                                'expected_path_count': expected,
                                'invoke_ms': {'samples': samples, 'median': median, 'p95': p95}}
        return {'method': _METHOD, 'repetitions_per_variant': repetitions, 'summary': summary}
    except (KeyError, TypeError, OverflowError):
        raise ExplanationError('invalid_report') from None


async def explain(report, known_secrets, *, client=None):
    """One explicit request, no tools, redirects, retries or provider error details."""
    data = allowed_data(report)
    try:
        url, key, model = live_agent._url_and_key()
        secrets = set(known_secrets) | {key}
        payload = {'model': model, 'messages': [
            {'role': 'system', 'content': _SYSTEM},
            {'role': 'user', 'content': json.dumps(data, ensure_ascii=False, allow_nan=False)},
        ]}
        repo = os.environ.get('GITHUB_REPOSITORY', '')
        prohibited = secrets | ({repo} if repo else set())
        if (live_agent._contains_secret(url, prohibited) or live_agent._contains_secret(payload, prohibited)
                or (repo and repo in key)):
            raise ExplanationError('unsafe_request')
        owned = client is None
        if owned:
            transport = httpx.AsyncHTTPTransport(retries=0, trust_env=False)
            client = httpx.AsyncClient(transport=transport, timeout=30, trust_env=False, follow_redirects=False)
        try:
            response = await client.post(url, json=payload, headers={'Authorization': 'Bearer ' + key}, follow_redirects=False)
            response.raise_for_status()
            result = response.json()
            choices = result['choices']
            if not isinstance(choices, list) or len(choices) != 1:
                raise ValueError()
            choice = choices[0]
            message = choice['message']
            content = message['content']
            if (choice.get('finish_reason') not in (None, 'stop') or message.get('tool_calls')
                    or not isinstance(content, str) or not content.strip() or len(content) > 10000
                    or live_agent._contains_secret(content, secrets)):
                raise ValueError()
            return content
        finally:
            if owned:
                await client.aclose()
    except ExplanationError:
        raise
    except httpx.TimeoutException:
        raise ExplanationError('provider_timeout') from None
    except Exception:
        raise ExplanationError('provider_failed') from None
