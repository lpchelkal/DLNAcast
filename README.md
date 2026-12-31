# DLNAcast

**English** | [Русский](README.ru.md)

Play local videos from a MacBook on a DLNA TV over your home network. DLNAcast finds the TV, lets you choose audio and embedded subtitles, and uses FFmpeg to convert incompatible video when needed.

The example profile targets Full HD, H.264, SDR and AAC stereo. You can review and edit the settings DLNAcast recommends for each TV.

## Interface language

The first time you run `./cast.sh` or `./cast.sh --devices`, choose **English** or **Русский**. Existing installations also get this prompt if no preference has been saved. Cancel to exit without changes.

Run `./cast.sh --language` to switch languages. The preference is stored locally in `config/language` and applies to DLNAcast dialogs, notifications, terminal controls and help. Switching languages preserves TV profiles and playback history. Help, cleanup and profile updates run without prompting and use English until you choose a language. File names, media metadata, macOS controls and FFmpeg diagnostics retain their original language.

## Requirements

- A TV that acts as a **DLNA Digital Media Renderer (DMR)** and supports UPnP AVTransport. Browsing shared folders alone is insufficient.
- A shared local network that allows SSDP discovery and lets the TV reach the HTTP server on your MacBook.
- [Python 3.9 or later](https://www.python.org/downloads/macos/) with pip or venv. The first download of FFmpeg requires internet access.
- macOS with Bash, `osascript` and `/usr/bin/caffeinate`. Native AppKit dialogs wrap long labels and scroll through long lists.

## Quick start

Download and extract the project archive. Turn on the TV, connect it to the same network as your MacBook, and open the extracted folder in Terminal. Run

```bash
./cast.sh
```

1. DLNAcast finds Python automatically. If it is missing, install Python using the link above and run the command again.
2. Choose the interface language. DLNAcast checks for a working local FFmpeg and, if needed, uses pip to install the binary from `imageio-ffmpeg` in `.deps`. This leaves your system Python packages unchanged.
3. Choose a TV, review the recommended settings and click **Apply**. DLNAcast creates `config/config.ini` and a separate device profile, then opens the video picker.

Subsequent launches reuse the saved settings and FFmpeg. Use `./cast.sh --devices` to change TVs or `./cast.sh --help` to list options. These commands do not install FFmpeg. Use one option at a time.

Select a file, then choose an audio track and embedded subtitles when available. If conversion is required, choose an option and click **Next**.

- **Stream now (experimental)** starts playback after buffering and continues encoding in the background.
- **Convert and play** prepares a temporary copy before starting playback.
- **Convert for later** saves an MP4 for another session. The TV can be offline.
- **Keep original video** sends the original video stream, which the TV may reject. Audio settings still apply.
- **Cancel** or Esc exits without starting playback.

Keep the terminal open during conversion and playback.

## Embedded subtitles

DLNAcast offers subtitle selection after audio selection, even for a single subtitle track. It skips this step if no supported tracks are available. Each entry shows the language, title, format and forced flag when present.

- **No subtitles** is the default. DLNAcast adds no text to the picture. When playing the original file directly, the TV may enable its own built-in subtitle display.
- **Selecting a track** burns subtitles into the picture using FFmpeg. This works even if the TV cannot decode that subtitle format. It requires conversion even for compatible videos or when compatibility checks are disabled. You can stream, convert and play, or prepare a cached copy. The original file stays intact.

Supported text tracks include SRT, ASS/SSA, WebVTT, MP4 Text and Text. Bitmap tracks include PGS, DVD, DVB and XSUB. FFmpeg needs the appropriate decoders and filters, including the `subtitles` filter with libass for text. External subtitle files are not loaded.

Burned-in subtitles cannot be turned off with the remote. Restart playback to change tracks. DLNAcast automatically reuses a cached copy with the same selected audio and subtitles.

## TV selection and device profiles

Run `./cast.sh --devices` to change TVs. DLNAcast discovers devices using SSDP and checks for AVTransport. The current TV is marked in the list. Confirm your choice even if there is only one device. The command exits without playing a video. Cancel to keep your current configuration.

DLNAcast queries the TV for its model, commands and input formats over UPnP. It matches the manufacturer, model and network name against its local database. Unknown devices use advertised DLNA capabilities and a baseline Full HD, H.264, SDR and AAC stereo profile.

- **Device settings** in `config/devices/<target>.ini` override the corresponding settings in `config.ini`. They cover frame size, codecs, pixel formats, HDR, output codec and pixel format, audio codec and channel count.
- **Shared settings** in `config.ini` cover the network interface, video checks, bitrates, hardware acceleration, audio mode, cache and buffering.
- **Edit manually** opens the INI editor. Click **Next** to review changes before applying them. You can also edit a saved profile directly. Reselecting a TV loads its saved profile.

Switching TVs changes only `target` in an existing `config.ini`. DLNAcast saves a UUID when available, otherwise an IPv4 address. If the TV is unavailable at playback time, retry or select another TV. DLNAcast keeps your file, audio and subtitle selections but may need to prepare the video again for the new profile.

### Model database and updates

The bundled database works offline. The [LG](config/profiles/lg.json) and [Samsung](config/profiles/samsung.json) files list model and series codes, years, presets and sources. Several codes may refer to the same device. Check settings manually if the TV only reports a generic name.

| Label | Basis for the recommendation |
|---|---|
| `tested` | Playback was tested on a device. Individual format combinations may still fail. |
| `documented` | Based on model and decoder documentation. DLNA playback may have additional limits. |
| `baseline` | A known series with conservative settings supplemented by advertised DLNA formats. |

The `fhd` preset targets 1920 × 1080 and H.264. The `uhd`, `uhd10` and `uhd10-hdr10` presets allow 3840 × 2160 and HEVC. The last two also allow 10-bit `yuv420p10le`. Only `uhd10-hdr10` enables HDR automatically. An HDR panel alone does not guarantee network HDR playback. Audio defaults to AAC stereo, or AC3 stereo if the TV advertises AC3 without AAC.

To check for updates, run

```bash
./cast.sh --update-profiles
```

The updater downloads two JSON files from the `main` branch of `lpchelkal/DLNAcast` on GitHub. It sends no TV names or addresses. After validating both files, it installs a newer version in `data/profiles.json`. Network failures, version mismatches and invalid data leave the current database intact. When publishing an update, increment `version` in both files.

Updates preserve `config.ini` and device profiles. To apply new recommendations, run `./cast.sh --devices`, select your TV and choose **New recommendation** if the values differ. Review them before clicking **Apply**. Saved settings are selected by default.

### Manual connection

Run `cp -n config/config.example.ini config/config.ini`, then replace the sample address in `config/config.ini` with your TV's IPv4 address or UUID. If no device profile exists for that ID, the main configuration supplies all settings.

```ini
[tv]
target = 123.123.1.123
interface =
```

## Live transcoding

When a video needs conversion and no matching copy exists, choose **Stream now (experimental)**. DLNAcast finds the TV, starts writing MPEG-TS to a temporary directory, then streams over HTTP after the initial buffer fills. The final size is unknown at startup. If your TV requires a file size or reports an unsupported format, end the session and choose **Convert and play**.

| `[streaming]` setting | Default | Purpose |
|---|---|---|
| `enabled` | `yes` | Show the streaming option. |
| `buffer_seconds` | `30` | Seconds of video to prepare before playback. Actual wait time depends on encoding speed. |
| `min_buffer_seconds` | `10` | Low-buffer warning threshold, from zero to the initial buffer size. |
| `save_to_cache` | `yes` | Save an MP4 at session end if caching is enabled and encoding completed from the beginning. |

Use a terminal at least 16 rows high to see encoding progress, speed and buffered time. Sustained speeds below 1× can interrupt playback. Encoding continues while paused.

**Seek from the terminal** using the arrow keys or a time followed by Enter. The TV may still show seek controls. If you use them, the server continues from the last confirmed position and tries to restore the TV clock if it resets. You can still pause and resume with the remote.

Seeking outside the buffer restarts FFmpeg at the requested position while keeping the session and stream URL. A short pause is normal. The terminal reports rejected commands. Some TVs count from the start of each segment. Use the terminal timeline in that case. For a full timeline and byte seeking with the remote, use **Convert and play** or a cached copy.

Allow enough space for the entire temporary recording and, if caching, an additional MP4. Quitting early removes the incomplete stream. Segments encoded from a nonzero offset are not cached.

## Preparing video for later

1. Run `./cast.sh`, select your video, audio and optional subtitles, then choose **Convert for later**.
2. Wait for the terminal to report completion. DLNAcast sends a macOS notification and exits without changing playback history.
3. Turn on the TV, run `./cast.sh` again and select **the original file and the same tracks**. Choose **Play cached copy** if prompted. No further conversion is needed.

Copies are stored in `data/cache/`. Keep the original in place. Cache matching uses its path, size, modification time, audio and subtitle track numbers, encoding settings and video filters. Ordinary playback does not populate the cache.

### Cache settings · `[cache]`

| Setting | Default | Purpose |
|---|---|---|
| `enabled` | `yes` | Set to `no` to disable advance conversion and cache lookup. Existing files remain on disk. |
| `max_size` | `20GB` | Total size of completed copies in MB or GB. The oldest copies are removed first. |
| `ttl` | `48h` | Retention since preparation in minutes (`m`), hours (`h`) or days (`d`). |

DLNAcast prunes the cache when preparing or playing a video and when saving a new copy. The new file needs free space before old copies can be removed. Git ignores the cache directory.

### Clearing cached and temporary files

```bash
./cast.sh --clean
```

This command **deletes all prepared copies without confirmation**, including unwatched videos and leftover temporary conversions. It works even with `enabled = no`. It preserves original videos, history, settings and logs. Cleanup is blocked during playback or preparation.

## Playback controls

The interactive terminal shows the TV address, file name, video and audio details, playback mode and current position. It updates from TV responses and shows `--:--:--` when the position is unknown.

| Action | Control |
|---|---|
| Pause or resume | Space or the TV remote |
| Back or forward 10 seconds | ← / → |
| Back or forward one minute | ↓ / ↑ |
| Edit or clear a time | Backspace / Esc |
| Jump to a time | Type `12:30` for 12 minutes and 30 seconds from the beginning, then press Enter. Hours are supported, e.g. `1:12:30`. |
| End playback | Q or Ctrl+C in the terminal |

Direct playback and prepared files also support remote seeking on compatible TVs. Terminal seeking requires the TV's `Seek` command. DLNAcast prevents idle system and display sleep during preparation and playback.

## Resuming playback

**Stream now** always starts at the beginning without a resume prompt. This lets the TV start its clock at zero. Seeking may reset the TV clock.

In other modes, a saved position gives you a choice of **Resume**, **Start over** or **Cancel**. Resuming seeks after playback starts and requires TV support for `Seek`.

DLNAcast saves positions locally in `data/history/` about every five seconds, on pause and at session end. Changing audio tracks keeps the position. Finishing a video clears it. Renaming, moving or modifying a file creates a separate history entry. To clear history, stop the app and remove the contents of `data/history/`.

## Next episode

After playback finishes, DLNAcast looks in the same folder for the next episode with the same series title and season. It recognizes `S01E01` and `1x01`. If multiple versions match, choose one from the list. The next episode only starts after confirmation.

Q and Ctrl+C save the position and exit without a prompt. When the remote stops playback, DLNAcast treats a position within five seconds of the end as completed. Missing position or duration information may prevent a prompt.

## File preparation

Supported extensions are `.mp4`, `.m4v`, `.mkv`, `.avi`, `.mov`, `.ts` and `.mpg`. Playback also depends on the codecs and the TV.

| Condition | Result |
|---|---|
| No subtitles, compatible video and a single compatible audio track in `auto` mode | Plays the original file directly. |
| No subtitles, multiple audio tracks or audio-only conversion | Creates a temporary copy with the selected audio and copies compatible video without re-encoding. |
| Full video conversion selected | Creates a temporary MP4, downscales while preserving aspect ratio if needed and converts PQ or HLG HDR to BT.709 SDR. |

The terminal shows progress and estimated time remaining for audio preparation and video conversion. If duration is unknown, it shows processed time. Full conversion finishes before playback starts.

At `9000k` video and `192k` audio, an hour of converted video takes about 4.1 GB. For video stream copying, use the source size as a guide. Ordinary temporary copies are removed at session end. All modes preserve the original.

## Configuration reference

Settings are read at launch. See the [complete example](config/config.example.ini). Git ignores local settings, device profiles and language preferences.

### Connection · `[tv]`

| Setting | Purpose |
|---|---|
| `target` | TV IPv4 address or DLNA UUID. A UUID lets DLNAcast find the TV after an address change. Keep one active `target` line. |
| `interface` | Local MacBook IPv4 address or interface name such as `en0`. Leave blank to search active Wi-Fi and Ethernet interfaces, falling back to the system route. |

### TV capabilities · `[video]`

| Setting | Example | Purpose |
|---|---|---|
| `enabled` | `yes` | Set to `no` or omit this section to skip video checks. Burning subtitles still requires conversion. Audio settings apply separately. |
| `max_width` | `1920` | Maximum frame width in pixels. |
| `max_height` | `1080` | Maximum frame height in pixels. |
| `codecs` | `h264` | Video codecs the TV can decode, e.g. `h264, hevc`. |
| `pixel_formats` | `yuv420p, yuvj420p` | Supported pixel formats using FFmpeg names. |
| `hdr` | `no` | Set to `yes` to allow direct HDR playback when all other checks pass. |

### Video encoding · `[transcoding]`

These settings apply during conversion only. The output codec and pixel format must appear in the corresponding lists under `[video]`.

| Setting | Example | Purpose |
|---|---|---|
| `video_codec` | `h264` | Output codec, either `h264` or `hevc`. |
| `pixel_format` | `yuv420p` | 8-bit output for either codec. HEVC also supports 10-bit `yuv420p10le`. |
| `video_bitrate` | `9000k` | Target bitrate. Lower values reduce file size and may reduce detail. |
| `max_bitrate` | `16000k` | Encoder ceiling, at least `video_bitrate`. |
| `hardware_acceleration` | `yes` | Try VideoToolbox first, then retry in software on failure. Set to `no` for software only. |

Use whole numbers in bits per second. The suffixes `k` and `M` mean thousands and millions. For example, `9000k` and `9M` are equivalent.

### Audio processing · `[audio]`

| Setting | Example | Purpose |
|---|---|---|
| `mode` | `auto` | Copy matching audio at its original bitrate. Choose `encode` to always re-encode. |
| `codec` | `aac` | Output codec, either `aac` or `ac3`. |
| `bitrate` | `192k` | Encoding bitrate. Use a standard AC3 value such as `448k` for 5.1. |
| `channels` | `2` | `1` for mono, `2` for stereo, `6` for 5.1. |

## Troubleshooting

| Problem | What to check |
|---|---|
| TV not found | Verify `target`, DMR support and SSDP access. If a VPN changes routing, set `interface` manually. |
| TV found but playback fails | Check that the TV can reach the local HTTP server and that the profile matches the device. |
| LG hangs after a streaming seek | If loading lasts 30 seconds, DLNAcast stops its own stream. On an HTTP 500 error during startup it checks for a stale session with a closed local server and may release it before retrying once. |
| Conversion fails | Check free disk space and FFmpeg errors in the terminal. Try `hardware_acceleration = no` to test software encoding. |

Each playback session overwrites `logs/playback.log`. Errors during preparation appear in the terminal.
