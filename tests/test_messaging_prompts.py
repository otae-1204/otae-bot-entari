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


def test_plain_and_quoted_prompts_only_accept_the_original_conversation():
    result = run_scenarios(r"""
from arclet.entari import MessageCreatedEvent, Session, listen
from satori import Quote, Text
from otae_bot.messaging.prompts import prompt, prompt_silently

other = make_account(self_id='another-bot')
answers = asyncio.Queue()
menu_ids = asyncio.Queue()

@listen(MessageCreatedEvent)
async def menu(session: Session):
    name = session.event.content.extract_plain_text()
    if name in ('/plain', '/quoted'):
        ask = prompt if name == '/plain' else prompt_silently
        for _ in range(2):
            reply = await ask(session, 'choose', timeout=3)
            answers.put_nowait(reply.extract_plain_text())

async def scenario():
    for name in ('/plain', '/quoted'):
        task = asyncio.create_task(say(name))
        menu_id = await asyncio.wait_for(menu_ids.get(), 3)
        await asyncio.sleep(0)

        def reply(text):
            return [Quote(menu_id, content=[Text('choose')]), Text(text)] if name == '/quoted' else text

        await say(reply('wrong account'), account=other)
        await say(reply('wrong channel'), private=True)
        await say(reply('wrong sender'), user='other')
        await say(reply('correct'))
        assert await asyncio.wait_for(answers.get(), 4) == 'correct'
        next_id = await asyncio.wait_for(menu_ids.get(), 3)
        if name == '/quoted':
            await say(reply('stale'))
        menu_id = next_id
        assert await say(reply('帮助')) == []
        assert await asyncio.wait_for(answers.get(), 4) == '帮助'
        await task

from unittest.mock import patch
original_send = Session.send

async def send(self, message, *args, **kwargs):
    result = await original_send(self, message, *args, **kwargs)
    if message == 'choose':
        menu_ids.put_nowait(result[0].id)
    return result

with patch.object(Session, 'send', send):
    run(asyncio.wait_for(scenario(), 10))
print('ALL-OK')
""", timeout=30)
    assert result.returncode == 0 and "ALL-OK" in result.stdout, result.stdout + result.stderr
