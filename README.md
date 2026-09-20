# RWR
A web based Radar Warning Receiver for mobile phones.

![Screenshot](/screenshot.png)

[Demo](https://falkp.no/rwr/)

## Explanation
For fun and aviation nerding. This "RWR" simulator has five modes: OSM, air, ground, MAR and SAT.

Click an object to target it. Hold top left to show real object names. Hold the BRA panel (bottom right) for 4s to open the object on an external site: OpenSky for air targets, Kystverket for ships, n2yo.com for satellites (no action for ground). If you get to close to a target, it will spike you.

### OSM
The RWR shows objects from openstreetmap. Supermarkets are shown as "DS" (SAM sites), fuel stations are "4" (MAD4, long range missiles), antennas are "EW" (early warning radar).

### Air
The RWR shows objects from [OpenSky Network](https://opensky-network.org/api), refreshed every 2s. Ranges 10KM/50KM.

### Mar
The RWR shows live ship positions from [AISStream](https://aisstream.io). AISStream only permits server-side connections, so the backend keeps one WebSocket to the stream (subscribed to the union of all active client bounding boxes, re-subscribing as you move) and the app polls it every 3s. Class A and Class B position reports are merged with static/voyage data (type 5/19/24) keyed by MMSI, so vessels carry ship type, length and beam, and the BRA panel shows the text form of the AIS navigational status. Ships are shown as "MC", or "LR" when their length is known to be under 40 ft. Ranges 1KM-50KM. Needs `AISSTREAM_KEY` in .env.

### Ground
The RWR streams live vehicle positions from [Entur](https://developer.entur.no/docs/open-services/vehicle-positions) over a WebSocket push (`graphql-transport-ws`), within a bounding box that follows you. Ranges 0.5KM-5KM. Transport modes map to threat symbology: buses/coaches are "F" (or "F+" when their position is estimated, i.e. `monitored=false`), metro and trams are "SA", trains are "AE", and boats/ferries are "MC". All Entur requests identify with the `ET-Client-Name` header (default `rwr-rwr`, override with `?etclient=`).

### SAT
The RWR shows satellites from [Space-Track.org](https://www.space-track.org), propagated with SGP4 and refreshed every 15s per position. Only active payloads (not debris/rocket bodies) within the selected ground-radius window are shown: 50KM, 200KM, 500KM. A satellite's ring position is its sub-satellite point (the spot directly below it), so an overhead pass plots near center. Satellite glyphs identify the constellation/operator: `ST` Starlink, `OW` OneWeb, `IR` Iridium, `GS` Globalstar, `GN` GPS/Galileo/GLONASS/BeiDou, `WX` weather/EO, `SS` space stations, and unknown sats fall back to their orbit class by altitude (`S` LEO, `N` MEO, `G` GEO/HEO); the hat marker is shown on MEO/GEO sats (≥5000km altitude). The TRACK alarm fires when a satellite is within 40km of your sub-point, independent of the selected range. The BRA panel shows the name, bearing, slant range, orbital altitude, elevation angle and optical visibility (VIS when sunlit, DARK in Earth's shadow); hold BRA to open the object on n2yo.com. Needs `SPACETRACK_USER`/`SPACETRACK_PASS` in .env (a free space-track account) and the `sgp4` python package (installed in the container image, or `pip install sgp4` locally). Space-track allows ~1 TLE query/hour, so the payload catalog is cached on disk and refreshed at most every 6 hours.

## Build container image
- Copy font to fonts/
- Download sound files from VTOL VR wiki and place in sounds/
- A small python backend is needed as a proxy to OSM. Build and run: `podman build -t rwr . && podman run -it --rm -p 8000:8000 rwr`

In .env add API keys (`OPENSKY_CLIENT_ID`, `OPENSKY_CLIENT_SECRET`, `AISSTREAM_KEY`, `SPACETRACK_USER`, `SPACETRACK_PASS`).
`RWR_API_BASE` (default empty = relative endpoints) is the
public base URL of this backend; the server injects it into the index.html it
serves. To protect the daily credit budget, the backend tracks `X-Rate-Limit-Remaining` and stretches the cache TTL when fewer than 100 credits are left, and honors `X-Rate-Limit-Retry-After-Seconds` after a 429 so it stops querying until OpenSky allows retries.

## Native mobile app

`mobile/` wraps the web app in a [Capacitor](https://capacitorjs.com/) project for
Android and iOS. The web app stays the single source of truth; `mobile/build-web.sh`
copies it into the app bundle.

- Backend endpoint comes from `RWR_API_BASE` in `.env` (e.g. `https://w.users.no/rwr`),
  embedded into the app bundle at build time; per-install override with `?api=` or
  `localStorage.setItem('rwr.api', url)`.
- Backend serves CORS (`Access-Control-Allow-Origin: *`, `OPTIONS` handled) for the
  native webview origin.
- See [`mobile/README.md`](mobile/README.md) for build and publish steps.

## Font
https://github.com/0x408/hornet-display

## Inspiration
F-16, F-18 and [Vtol VR](https://vtol-vr.fandom.com/wiki/Radar_Warning_Receiver_(RWR))

## Disclaimer
Vibecoded.
