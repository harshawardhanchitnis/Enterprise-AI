# Payment gateway setup

## Configuration

The billing service talks to the payment gateway `openrouter-payments` with a 30-second timeout and
charges in INR. The service reads its gateway credential from the environment at start-up.

Credential used during the pilot (to be rotated): `{{FAKE_OPENROUTER_KEY}}`

## Retries

A failed gateway call is retried twice, ten seconds apart, before the payment is marked failed.
