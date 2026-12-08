#include "extera/extera_intro_bot.h"

#include "lang/lang_keys.h"
#include "ui/widgets/fields/password_input.h"

#include "styles/style_intro.h"

namespace Intro {
namespace details {
namespace {

// Bot tokens look like "123456789:AA...": numeric bot id, colon, secret.
[[nodiscard]] bool LooksLikeBotToken(const QString &token) {
	static const auto RegExp = QRegularExpression(
		u"^\\d{5,}:[A-Za-z0-9_-]{30,}$"_q);
	return RegExp.match(token).hasMatch();
}

} // namespace

BotTokenWidget::BotTokenWidget(
	QWidget *parent,
	not_null<Main::Account*> account,
	not_null<Data*> data)
: Step(parent, account, data)
, _token(this, st::introPassword, tr::lng_oxd_bot_login_token()) {
	connect(_token, &Ui::PasswordInput::changed, [=] { hideError(); });

	setTitleText(tr::lng_oxd_bot_login_link());
	setDescriptionText(tr::lng_oxd_bot_login_desc());
	setErrorCentered(true);
}

void BotTokenWidget::resizeEvent(QResizeEvent *e) {
	Step::resizeEvent(e);
	_token->moveToLeft(contentLeft(), contentTop() + st::introPasswordTop);
}

void BotTokenWidget::setInnerFocus() {
	_token->setFocusFast();
}

void BotTokenWidget::activate() {
	if (_token->isHidden()) {
		Step::activate();
		_token->show();
	}
	setInnerFocus();
}

void BotTokenWidget::cancelled() {
	api().request(base::take(_sentRequest)).cancel();
}

void BotTokenWidget::submit() {
	if (_sentRequest) {
		return;
	}
	const auto token = _token->getLastText().trimmed();
	if (!LooksLikeBotToken(token)) {
		_token->showError();
		showError(tr::lng_oxd_bot_login_invalid());
		return;
	}
	hideError();
	_sentRequest = api().request(MTPauth_ImportBotAuthorization(
		MTP_int(0),
		MTP_int(ApiId),
		MTP_string(ApiHash),
		MTP_string(token)
	)).done([=](const MTPauth_Authorization &result) {
		_sentRequest = 0;
		finish(result);
	}).fail([=](const MTP::Error &error) {
		_sentRequest = 0;
		submitFail(error);
	}).handleFloodErrors().send();
}

void BotTokenWidget::submitFail(const MTP::Error &error) {
	const auto &type = error.type();
	if (MTP::IsFloodError(error)) {
		showError(tr::lng_flood_error());
	} else if (type == u"ACCESS_TOKEN_INVALID"_q
		|| type == u"ACCESS_TOKEN_EXPIRED"_q
		|| type == u"BOT_INVALID"_q) {
		_token->showError();
		showError(tr::lng_oxd_bot_login_invalid());
	} else if (!MTP::IgnoreError(error)) {
		showError(rpl::single(type));
	}
}

} // namespace details
} // namespace Intro
