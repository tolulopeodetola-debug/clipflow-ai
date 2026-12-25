# Import videos from links or Excel

In **Sources**, paste one file link per line or choose **Excel** and download the [template](../frontend/public/clipflow-sources.xlsx). Use the first sheet, literal text cells, up to 500 data rows and 2 MB. Do not share workbooks containing signed URLs.

| Column | Contents |
| --- | --- |
| A | Direct HTTPS file, Google Drive file, or supported social post URL |
| B | Creator, optional |
| C | Niche, optional |
| D | Authorized HTTPS file or Drive link corresponding to a social post in A. Leave blank for file sources or automatic YouTube matching. |

Direct links must end in .mp4, .mov, .m4v or .webm before any query string. The file server must return the media directly over HTTPS with a matching video type or application/octet-stream. No redirects, embedded account credentials, private addresses, alternate ports, playlists or login pages. Limit 2 GB per file. Drive requires separate server configuration and download permission.

## Retrieve a YouTube original

Choose **Retrieve original** on a saved YouTube row, paste watch links, or put URLs in column A. Confirm permission. An explicit file URL takes precedence. Otherwise ClipFlow looks for these sources in order.

1. **Local originals.** On the backend Mac, save an authorized copy to `~/Movies/ClipFlow Originals/<video-id>.mp4`. Supported alternatives use lowercase .mov, .webm or .m4v. Keep just one matching file. The ID is case-sensitive. The importer copies the original without moving or deleting it. Set CLIPFLOW_ORIGINALS_DIR to override the absolute directory.
2. **HTTPS library.** Optional CLIPFLOW_YOUTUBE_ORIGINALS_BASE points to your authorized media directory, without query parameters. The importer requests `<base>/<video-id>.mp4` using the normal HTTPS validation. A failed library request stops that row. Restart the backend after environment changes.
3. **Approved direct retrieval.** [YouTube API policies](https://developers.google.com/youtube/terms/developer-policies) require prior written YouTube approval for downloading audiovisual content. Only for approved IDs, retain the actual written approval in backend/storage/youtube-approvals/<video-id>.txt. The operator must verify its terms and remove expired authorizations. ClipFlow only checks for a nonempty record, and cannot independently authenticate it. Channel OAuth, a Creative Commons label and the import checkbox do not constitute this approval. The optional backend/requirements-youtube-import.txt dependency supports public, non-live, single-file HTTPS MP4 with a known size. No login cookies, playlist, remote scripts or access-control workarounds. Some videos will have no compatible format. If unavailable, request the original from the creator or [export your own uploads](https://support.google.com/youtube/answer/56100).

Matching uses a filename, not proof of content identity. Check the imported media and verify publication rights separately. If no source matches, the saved reference remains available for retry without a duplicate job.

Confirm permission to retrieve the files. Choose **Import videos** to save them or select local clipping and choose **Import and queue clips**. Registration alone creates references. Keep the page open for per-row results. Retry the same input after fixing failures. Linked rows skip repeat download and queueing. A matching file hash under a different reference requires manual linking in the registry. If a transfer succeeds but queueing fails, the file remains in the library.

The separate processing worker must be running to consume queued jobs. Use local Ollama and local transcription. Check model availability and disk space before large batches. The queue requests up to five clips per new video. Review rights, quality, panel results and approved handoffs before scheduling. No import action enables publishing or records a rights grant.

## API and storage

POST /api/v1/sources/acquire accepts multipart form data and requires the X-ClipFlow-Import header set to authorized. Supply file or links, optional creator and niche, and queue (default false). Pasted rows may have a tab and matching file URL. The server streams newline-delimited JSON with row, total, status and publishing_authorized=false, plus available video and job IDs or error detail. Check every row even after HTTP 200. Each row commits independently. File URLs are hashed for identity. Direct downloads pin a public IP while validating the original TLS hostname. File validation uses FFprobe and SHA-256. Existing source, video and processing tables are reused.
