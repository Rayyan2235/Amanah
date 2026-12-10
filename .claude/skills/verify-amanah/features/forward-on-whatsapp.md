# Forward on WhatsApp

A donor forwards an appeal to Amanah's WhatsApp number and gets the same result as on the web, as a text reply with the give safely link. Not built yet (Layer 4).

## Sub-features

* Text forwards and photo forwards.
* Reply arrives after the webhook answers, from a background job.
* Same result as the web page for the same appeal.

## How to get to it

Forward the appeal to the Amanah number in WhatsApp and wait for the reply.

## Driving it with an HTTP client

To write when the webhook lands: post a Twilio shaped form to the webhook with a signed request, then read the queued reply. Needs the Twilio secrets; without them, mark the run unverified.

## Gotchas

* A real phone run is the only full proof; a local run proves the webhook and job, not delivery.
