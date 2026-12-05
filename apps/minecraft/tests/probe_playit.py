"""Тимчасово: які варіанти тіла /v1/tunnels/create playit розбирає (з поганим ключем — чекаємо auth, а не validation)."""
import json, os, sys, urllib.request, urllib.error
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
import mc  # noqa
AID = '8f1f6a9e-2d7b-4c6e-9a51-3b2f0c4d5e6f'
cfg = {'fields': [{'name': 'local_ip', 'value': '127.0.0.1'}, {'name': 'local_port', 'value': '25565'}]}
base = {'ports': {'type': 'tunnel-type', 'details': 'minecraft-java'},
        'origin': {'type': 'agent', 'data': {'agent_id': AID, 'config': cfg}},
        'enabled': True, 'alloc': None, 'name': 'hata-minecraft', 'firewall_id': None}
V = {'full': base,
     'no_nulls': {k: v for k, v in base.items() if v is not None},
     'agent_null': dict(base, origin={'type': 'agent', 'data': {'agent_id': None, 'config': cfg}}),
     'empty': {}}
for path in ('/v1/tunnels/create', '/tunnels/create'):
    for k, b in V.items():
        for key in ('bad-key', None):
            print(path, k, 'key' if key else 'nokey', '→', mc.playit_call(path, b, key))
