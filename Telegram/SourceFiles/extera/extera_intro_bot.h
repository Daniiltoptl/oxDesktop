#pragma once

#include "intro/intro_step.h"

namespace Ui {
class PasswordInput;
} // namespace Ui

namespace Intro {
namespace details {

// Login step that signs in with a bot token (auth.importBotAuthorization).
class BotTokenWidget final : public Step {
public:
	BotTokenWidget(
		QWidget *parent,
		not_null<Main::Account*> account,
		not_null<Data*> data);

	void setInnerFocus() override;
	void activate() override;
	void cancelled() override;
	void submit() override;

	bool hasBack() const override {
		return true;
	}

protected:
	void resizeEvent(QResizeEvent *e) override;

private:
	void submitFail(const MTP::Error &error);

	object_ptr<Ui::PasswordInput> _token;
	mtpRequestId _sentRequest = 0;

};

} // namespace details
} // namespace Intro
