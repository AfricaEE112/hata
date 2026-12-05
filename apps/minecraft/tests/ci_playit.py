"""CI: API playit.gg відповідає так, як чекає mc.py (прив'язка агента кодом). Справжній акаунт не потрібен."""
import os
import secrets
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
import mc  # noqa: E402

code = secrets.token_hex(5)
st, data = mc.playit_call('/claim/setup', {'code': code, 'agent_type': 'self-managed', 'version': 'hata-ci'})
print('claim/setup →', st, data)
assert st == 'success' and data in ('WaitingForUserVisit', 'WaitingForUser'), (st, data)
st, data = mc.playit_call('/claim/exchange', {'code': code})
print('claim/exchange →', st, data)
assert st == 'fail', (st, data)                       # ще не підтверджено — «fail», не «error»
st, data = mc.playit_call('/v1/agents/rundata', {}, 'not-a-real-key')
print('rundata з поганим ключем →', st, str(data)[:200])
assert st in ('error', 'fail'), st
print('OK')
