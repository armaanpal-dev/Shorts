# Connect a YouTube channel and upload Shorts

The webpage connects a channel using Google's popup consent screen. Each finished Short has visibility, audience and rights controls and an explicit upload confirmation. The PC sends the rendered MP4 and the current title, description, tags and hashtags to YouTube. Download buttons still work independently.

## Google configuration

1. Open https://console.cloud.google.com/ and select or create your project.
2. Enable **YouTube Data API v3** in APIs & Services → Library.
3. In **Google Auth Platform**, configure Branding and Audience. For personal testing, keep the app in Testing and add your Google account as a test user. Configure your app's real contact details, homepage and any policies Google requests before opening it to other users.
4. Under Clients, create an OAuth client of type **Web application**. Add these **Authorized JavaScript origins**:
   - `https://shorts.anotherdev.in`
   - `https://shortlist-shorts.vercel.app`
   - `http://localhost:8080` and `http://127.0.0.1:8080` if used locally.
5. In Data Access, configure `https://www.googleapis.com/auth/youtube.upload` and `https://www.googleapis.com/auth/youtube.readonly`. Google may require OAuth verification before wider use.
6. Add the public client ID (ending in `.apps.googleusercontent.com`) to the PC's `.env.local`:

   ```dotenv
   YOUTUBE_CLIENT_ID=your-client-id.apps.googleusercontent.com
   ```

This implementation uses Google's token model: no client secret, refresh token or redirect callback is needed. The temporary processing-tunnel hostname is not the website's JavaScript origin.

Restart `start-local-web.bat` to load the configuration and publish the updated website. Keep the PC awake and the launcher running.

## Use

Click **Connect YouTube channel**, choose the correct Google account/channel and approve the two permissions. The page shows the connected channel name. For each completed Short, review the MP4 and publishing fields, choose visibility (Private by default), explicitly choose whether it is made for kids, confirm publishing rights, and click Upload this Short. Confirm the channel and visibility in the dialog.

Uploads use the publishing fields currently shown in the form. Saving edits separately updates the downloadable publishing kit. YouTube processes the uploaded video independently and determines whether it appears as a Short. Separate SRT caption uploads and scheduling are not included.

Google access tokens stay in browser/PC process memory and are never saved to local storage, the database or project packages. The browser stores a random private connection key, allowing the page to restore the channel after a reload. Keep this key private. Connections expire with Google authorization (about an hour), on a processing-service restart, or when disconnected. Automatic token renewal requires a separate authorization-code/refresh-token setup and is not enabled. Disconnect removes the saved connection and requests Google revocation; an active upload may consequently stop. No automatic or scheduled uploads occur.

Uploads run on the PC in background threads, with at most two at once. Status/video IDs are saved against the private project. Repeated clicks do not start another upload of the same clip to the same channel. If an upload's final outcome is unknown after an interruption, check YouTube Studio before retrying; the app blocks an automatic duplicate. Failed uploads that never started sending video can be retried. This upload runner does not survive a PC/API restart or automatically resume failed network transfers.

## Validation and limits

Mocked tests cover channel authorization, project isolation, confirmation/metadata validation, upload HTTP requests, duplicate prevention and uncertain outcomes. Real Google consent, quotas, channel restrictions and uploads require the configured Google project and an authorized test channel. No video should be uploaded as a test without the user's confirmation.

Official references:

- https://developers.google.com/identity/oauth2/web/guides/use-token-model
- https://developers.google.com/youtube/v3/guides/using_resumable_upload_protocol
- https://developers.google.com/youtube/v3/docs/videos/insert
