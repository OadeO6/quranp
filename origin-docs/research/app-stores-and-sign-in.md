# Research: app store rules and sign-in

*Read 2026-12-21. Store rules change often: check again before launch. The app itself is the front end's work; this lists only what the backend must make possible.*

## Accounts

| rule | source | what the backend needs |
|---|---|---|
| An app without significant account features must be usable without a login | [Apple 5.1.1(v)](https://developer.apple.com/app-store/review/guidelines/) | guest accounts |
| An app that offers account creation must offer account deletion inside the app | [Apple 5.1.1(v)](https://developer.apple.com/app-store/review/guidelines/) | a delete call |
| The same, plus a web page where deletion can be requested; the person's data must go too | [Google Play](https://support.google.com/googleplay/android-developer/answer/13327111) | a delete call and a simple page |
| An app that offers Google or Facebook sign-in must also offer a more private one, which Sign in with Apple satisfies | [Apple 4.8](https://developer.apple.com/app-store/review/guidelines/) (the last part is our reading) | a sign-in service that supports both |

## Payments

* **Apple:** unlocking features in an app must use in-app purchase ([3.1.1](https://developer.apple.com/app-store/review/guidelines/)).
* **Google:** paid digital features and subscriptions must use Google Play billing, with exceptions in some countries ([payments policy](https://support.google.com/googleplay/android-developer/answer/9858738)).
* **For us:** if we charge, purchases come through the stores. The backend checks them and changes the person's plan. Nothing else needs to know about payments.

## A sign-in service

| | Firebase Authentication | Our own |
|---|---|---|
| guests who can sign in later | [yes](https://firebase.google.com/docs/auth/ios/anonymous-auth), by linking a sign-in to the guest account | we build it |
| cost | [free up to 50,000 active people a month](https://firebase.google.com/pricing); whether guests count is not stated | our time, and the risk of handling passwords |
| notifications | Firebase also sends these, at no charge | still needs a service |

Firebase fits well. Supabase and Auth0 offer similar things; we haven't compared them in detail. Because we use our own ID for each person, this choice can be changed later.

## File storage

Cloudflare R2: no charge for downloads; 10 GB, 1 million writes and 10 million reads a month free, then $0.0185 per GB a month ([pricing](https://developers.cloudflare.com/r2/pricing/)).
