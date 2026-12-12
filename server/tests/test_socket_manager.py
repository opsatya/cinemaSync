from app.models import Room
from app.socket_manager import socketio


def _create_room(host_id='host-1', **overrides):
    data = {
        'host_id': host_id,
        'name': 'Test Room',
        'movie_source': {'type': 'direct_link', 'value': 'http://example.com/x.mp4'},
    }
    data.update(overrides)
    return Room.create_room(data)


def test_disconnect_removes_participant_from_room(app, make_jwt):
    room = _create_room(host_id='host-1')

    host_client = socketio.test_client(app, auth={'token': make_jwt(user_id='host-1')})
    joiner_client = socketio.test_client(app, auth={'token': make_jwt(user_id='user-2')})
    assert host_client.emit('join_room', {'room_id': room['room_id']}, callback=True) == {'ok': True}

    ack = joiner_client.emit('join_room', {'room_id': room['room_id']}, callback=True)
    assert ack == {'ok': True}

    mid_state = Room.find_by_id(room['room_id'])
    assert len(mid_state['participants']) == 2

    joiner_client.disconnect()

    final_state = Room.find_by_id(room['room_id'])
    remaining_ids = {p['user_id'] for p in final_state['participants']}
    assert remaining_ids == {'host-1'}

    host_client.disconnect()


def test_join_room_payload_includes_playlist_and_privacy_fields(app, make_jwt):
    room = _create_room(host_id='host-1', is_private=True)
    Room.get_collection().update_one(
        {'room_id': room['room_id']},
        {'$set': {'playlist': [{'item_id': 'item-1', 'type': 'direct_link', 'value': 'http://example.com/2.mp4'}]}},
    )

    client = socketio.test_client(app, auth={'token': make_jwt(user_id='user-2')})
    ack = client.emit('join_room', {'room_id': room['room_id']}, callback=True)
    assert ack == {'ok': True}

    received = client.get_received()
    room_joined_events = [e for e in received if e['name'] == 'room_joined']
    assert len(room_joined_events) == 1
    payload = room_joined_events[0]['args'][0]['room']
    assert payload['playlist'] == [{'item_id': 'item-1', 'type': 'direct_link', 'value': 'http://example.com/2.mp4'}]
    assert payload['is_private'] is True
    assert payload['password_required'] is False

    client.disconnect()


def test_join_inactive_room_is_rejected(app, make_jwt):
    room = _create_room(host_id='host-1')
    Room.deactivate_room(room['room_id'])

    client = socketio.test_client(app, auth={'token': make_jwt(user_id='user-2')})
    ack = client.emit('join_room', {'room_id': room['room_id']}, callback=True)
    assert ack == {'error': 'Room is no longer active', 'code': 'room_closed'}

    client.disconnect()


def test_host_refresh_does_not_close_room(app, make_jwt):
    """Regression: a host alone in the room who refreshed the page used to get
    the room deactivated on disconnect and was then locked out of it."""
    room = _create_room(host_id='host-1')
    first = socketio.test_client(app, auth={'token': make_jwt(user_id='host-1')})
    assert first.emit('join_room', {'room_id': room['room_id']}, callback=True) == {'ok': True}
    first.disconnect()

    assert Room.find_by_id(room['room_id'])['is_active'] is True
    again = socketio.test_client(app, auth={'token': make_jwt(user_id='host-1')})
    assert again.emit('join_room', {'room_id': room['room_id']}, callback=True) == {'ok': True}
    again.disconnect()


def test_closing_one_of_two_tabs_keeps_user_in_room(app, make_jwt):
    room = _create_room(host_id='host-1')
    tab1 = socketio.test_client(app, auth={'token': make_jwt(user_id='user-2')})
    tab2 = socketio.test_client(app, auth={'token': make_jwt(user_id='user-2')})
    tab1.emit('join_room', {'room_id': room['room_id']}, callback=True)
    tab2.emit('join_room', {'room_id': room['room_id']}, callback=True)

    tab1.disconnect()
    assert [p['user_id'] for p in Room.find_by_id(room['room_id'])['participants']] == ['user-2']
    tab2.disconnect()
    assert Room.find_by_id(room['room_id'])['participants'] == []


def test_only_host_can_update_playback_and_viewers_receive_it(app, make_jwt):
    room = _create_room(host_id='host-1')
    host = socketio.test_client(app, auth={'token': make_jwt(user_id='host-1')})
    viewer = socketio.test_client(app, auth={'token': make_jwt(user_id='user-2')})
    host.emit('join_room', {'room_id': room['room_id']}, callback=True)
    viewer.emit('join_room', {'room_id': room['room_id']}, callback=True)
    viewer.get_received()

    bad = viewer.emit('update_playback', {'room_id': room['room_id'],
                                          'playback_state': {'is_playing': True, 'current_time': 5}}, callback=True)
    assert bad['code'] == 'host_only'

    ok = host.emit('update_playback', {'room_id': room['room_id'],
                                       'playback_state': {'is_playing': True, 'current_time': 42.5}}, callback=True)
    assert ok == {'ok': True}
    updates = [e for e in viewer.get_received() if e['name'] == 'playback_updated']
    assert updates and updates[-1]['args'][0]['playback_state']['is_playing'] is True
    assert updates[-1]['args'][0]['playback_state']['current_time'] >= 42.5

    invalid = host.emit('update_playback', {'room_id': room['room_id'],
                                            'playback_state': {'is_playing': 'yes', 'current_time': -1}}, callback=True)
    assert invalid['code'] == 'validation_error'
    host.disconnect()
    viewer.disconnect()


def test_chat_requires_joining_and_is_length_limited(app, make_jwt):
    room = _create_room(host_id='host-1')
    c = socketio.test_client(app, auth={'token': make_jwt(user_id='user-2', name='Asha')})
    assert c.emit('chat_message', {'room_id': room['room_id'], 'message': 'hi'}, callback=True)['code'] == 'not_in_room'

    c.emit('join_room', {'room_id': room['room_id']}, callback=True)
    c.get_received()
    assert c.emit('chat_message', {'room_id': room['room_id'], 'message': 'x' * 2000}, callback=True) == {'ok': True}
    msg = [e for e in c.get_received() if e['name'] == 'new_chat_message'][0]['args'][0]
    assert len(msg['message']) == 500
    assert msg['user_name'] == 'Asha'
    c.disconnect()


def test_late_joiner_gets_elapsed_playback_position(app, make_jwt):
    from datetime import datetime, timedelta
    room = _create_room(host_id='host-1')
    Room.get_collection().update_one({'room_id': room['room_id']}, {'$set': {'playback_state': {
        'is_playing': True, 'current_time': 100.0, 'last_updated': datetime.utcnow() - timedelta(seconds=30)}}})
    c = socketio.test_client(app, auth={'token': make_jwt(user_id='user-2')})
    c.emit('join_room', {'room_id': room['room_id']}, callback=True)
    joined = [e for e in c.get_received() if e['name'] == 'room_joined'][0]['args'][0]['room']
    assert 129 <= joined['playback_state']['current_time'] <= 132
    c.disconnect()
