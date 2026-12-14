"""Multi-step dialogs through the Entari event path."""

from tests.support.dispatch import run_scenarios


def test_next_mode_scopes_replies_and_replaces_conflicting_menus():
    result = run_scenarios(r"""
from arclet.entari import MessageCreatedEvent, Session, listen
from otae_bot.config import settings
from otae_bot.messaging.prompts import prompt_silently

other = make_account(self_id=default_account.self_id, platform='other')
answers = {}
finished = {'/menu one': asyncio.Event(), '/menu two': asyncio.Event()}

@listen(MessageCreatedEvent)
async def open_menu(session: Session):
    name = session.event.content.extract_plain_text()
    if name in {'/menu one', '/menu two'}:
        answer = await prompt_silently(session, name, timeout=3)
        answers[name] = None if answer is None else answer.extract_plain_text()
        finished[name].set()

async def wait_for_menu(name):
    for _ in range(100):
        if ('100', name) in default_account.protocol.sent:
            return
        await asyncio.sleep(0.01)
    raise AssertionError(name)

async def scenario():
    with settings.override({'otae': {'accounts': [{'id': 'qq:test-bot', 'quote_reply': 'next'}]}}):
        first = asyncio.create_task(say('/menu one'))
        await wait_for_menu('/menu one')
        second = asyncio.create_task(say('/menu two'))
        await wait_for_menu('/menu two')
        await asyncio.wait_for(finished['/menu one'].wait(), 1)
        assert answers == {'/menu one': None}, answers
        await say('wrong user', user='other user')
        await say('wrong group', group='200')
        await say('wrong account', account=other)
        account, event = incoming('wrong channel type')
        event.channel = Channel('100', ChannelType.DIRECT)
        event.guild = None
        await app.handle_event(account, event)
        assert not finished['/menu two'].is_set(), answers
        await say('2')
        await asyncio.wait_for(finished['/menu two'].wait(), 1)
        assert answers['/menu two'] == '2', answers
        await asyncio.gather(first, second)

run(scenario())
print('ALL-OK')
""", timeout=30)
    assert result.returncode == 0 and "ALL-OK" in result.stdout, result.stdout + result.stderr
