"""Контакты аккаунта и локальное сравнение списков."""

from telethon import functions, types, utils

import tg_client
import tg_data


def compare(args):
    contacts = tg_data.read_records(args.contacts)
    participants = {tg_data.record_id(item) for item in tg_data.read_records(args.participants)}
    common = args.mode == 'common'
    return {'contacts': [item for item in contacts if (tg_data.record_id(item) in participants) == common]}


async def run(client, args):
    if args.action == 'list':
        result = await client(functions.contacts.GetContactsRequest(hash=0))
        users = result.users
        if args.with_dialog:
            dialog_ids = {dialog.id async for dialog in client.iter_dialogs() if isinstance(dialog.entity, types.User)}
            users = [user for user in users if user.id in dialog_ids]
        return {'contacts': [tg_data.user_data(user) for user in users]}
    peer = await tg_client.target(client, args)
    if not isinstance(peer, types.InputPeerUser):
        raise ValueError('Контакт должен быть пользователем')
    user = utils.get_input_user(peer)
    result = dict(user_id=peer.user_id, action=args.action, dry_run=args.dry_run)
    if not args.dry_run:
        if args.action == 'add':
            await client(functions.contacts.AddContactRequest(
                id=user, first_name=args.first_name, last_name=args.last_name, phone=args.phone))
        else:
            await client(functions.contacts.DeleteContactsRequest(id=[user]))
    return result
