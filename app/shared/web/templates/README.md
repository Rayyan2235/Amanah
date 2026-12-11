# CourtyardScene

Amanah's world drawn as one inline SVG: a mosque courtyard in the hour before iftar, with a star tiled wall, one hanging lantern, and the sun or moon over it. It is a Silhouette scene in Kiln's terms, and it follows the visitor's clock like LivingSky.

Why: a donor should see at a glance that this page is Amanah and nothing else.

**The consumer provides:** a place for it in the page (`{% include "scene.html" %}`), and `app.js` loaded if the sky should follow the clock. Without the script it stays at dusk.

* Three motifs, one culture: the sky, the star tiled wall (Amanah's eight point star, drawn in the scene's own tile pattern), and one lantern. The sun or moon belongs to the sky.
* Mood: `data-sky` is dawn (5 to 8), day (8 to 17), dusk (17 to 20) or night. The server renders dusk. Colours change over `dur-mood`, and they still follow the clock under reduced motion.
* Colours: the sky is `sky-<mood>-top` to `sky-<mood>-low` over the whole scene; the wall is `paper-sunk` mixed toward the sky, with tiles and lines in `land`; the lantern glass is `glow`; the moon and night stars are `on-art`; the sun is `signal` at dawn and a pale gold from `glow` by day. Gradients and `glow` stay inside the art.
* Text on the sky: `ink` at dawn and day, `on-art` at dusk and night, kept in the sky's upper part, where it reads at 3:1 or better (tested from `tokens.css`).
* Phones (under 960 px): full bleed, `scene-phone` tall, with the headline on the sky. The headline fills the sky, so the scene draws only the sky and the wall: no lantern, no sun or moon and no night stars, since nothing may sit on the headline's letters.
* 960 px and up: Kiln Split. The scene is framed with `radius-frame` in the right 7 columns, at least `scene-wide` tall, with the lantern a third in from the right and the sun or moon on the left. Up to 24 night stars.
* Motion (Kiln principle 4), from 960 px only: the lantern sways 2 degrees each way around its hanging point, one pass per `dur-drift` with `ease-inout`, and at night each star fades between full and half opacity on its own delay (`--i`). `app.js` pauses both while the scene is off screen (`--scene-play`). Under reduced motion nothing moves; the colours still follow the clock.
* Framed use: the stats page's empty state shows it `scene-stats` tall with `radius-frame`, at the current mood. No text sits on that sky, so it draws the lantern, the sun or moon and the night stars at every width; on a phone they stay still.
* `aria-hidden="true"`, no text inside, nothing loaded from outside the page.
* Outside the page (plan 11): `static/share.png` is this scene at dusk, 1200 by 630, captured once in headless Chrome and committed. Every page's link preview uses it (`og:image`, an absolute address from `public_base`). The tab icon `static/icon.svg` is the scene's eight point star in `accent` on a `paper` rounded square; the page's `theme-color` is the same paper. Neither has text. Recapture the picture if the scene's art changes.
* One per screen: it is the screen's one loud moment, so it never shares a screen with a result.
