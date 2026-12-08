#pragma once

class PeerData;

namespace MTP {
class Error;
} // namespace MTP

namespace Main {
class Session;
} // namespace Main

namespace Extera::BotAccount {

// Sessions signed in with a bot token (auth.importBotAuthorization).
// Bots cannot list dialogs or read history, so the client remembers every
// chat that showed up in this session and rebuilds the chat list from the
// last known message of each one (messages.getMessages works for bots).
[[nodiscard]] bool Is(not_null<const Main::Session*> session);

// Starts remembering chats for this session; safe to call repeatedly.
void Track(not_null<Main::Session*> session);

struct Dialogs {
	QVector<MTPMessage> messages;
	QVector<MTPDialog> dialogs;
	QVector<MTPUser> users;
	QVector<MTPChat> chats;
};

// Loads the remembered chats; `done` always fires, possibly with nothing.
void LoadDialogs(
	not_null<Main::Session*> session,
	Fn<void(Dialogs)> done);

// Bots get BOT_METHOD_INVALID from messages.getHistory, so a chat shows
// the recent messages this session has seen there, fetched by id.
// Returns 0 when nothing is remembered for the peer.
[[nodiscard]] mtpRequestId RequestHistory(
	not_null<PeerData*> peer,
	Fn<void(const MTPmessages_Messages &)> done,
	Fn<void(const MTP::Error &)> fail);

} // namespace Extera::BotAccount
