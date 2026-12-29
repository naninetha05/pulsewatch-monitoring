# Your first check and alert

Use a disposable installation and a service you control for this walkthrough.

1. Follow the Docker quickstart in the README. Open the dashboard and check that Local API becomes Up.
2. Open Worker & alert delivery. Confirm the worker is Online. If a check stays Waiting, confirm its exact URL is approved in the worker policy. Creating a monitor does not approve its target.
3. Configure an email or webhook destination using the notification section in OPERATIONS.md. Keep credentials in the private channel configuration. Check that the dashboard shows at least one channel.
4. Add a separate test service you control. Use two failure confirmations and two recovery confirmations. Arrange for the test service to return HTTP 503 long enough for two checks, then HTTP 200 long enough for two more checks. Avoid changing a production service.
5. Confirm the incident opens and later closes. Record its ID and compare it with the delivery history. Verify both messages at the actual destination.

## When an alert does not arrive

- No incident yet means the failure threshold may not have been reached. Read the monitor's confirmation progress and rule settings.
- No channels means PulseWatch can record incidents without sending notifications.
- Deferred by quiet hours means the configured local quiet window is holding the notification. Critical alerts bypass quiet hours by default unless that setting is disabled.
- Retry pending means a delivery attempt failed. Check the error category and destination configuration.
- Sent to provider means the provider accepted the request. Check the recipient inbox, spam folder or receiver logs to confirm receipt.
- An offline worker cannot perform scheduled checks or dispatch queued notifications. Check its process, policy and database connection.

## Tell us where you got stuck

Record your operating system, setup method, time to the first check and time to the first received alert. Describe the first unclear step and whether you could explain why the incident opened.

Share feedback through GitHub Discussions. Remove keys, credentials, private URLs and recipient addresses before sharing.
