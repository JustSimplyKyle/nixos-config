import argparse
import array
import contextlib
import json
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import unquote, urlparse


DEFAULT_MODEL = "OpenVINO/whisper-large-v3-turbo-int8-ov"
SAMPLE_RATE = 16000
DEFAULT_LIVE_CHUNK_SECONDS = 5.0
DEFAULT_MEDIA_CHUNK_SECONDS = 30.0
STDERR_LIMIT_BYTES = 16384

URL_SCHEME_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*://")

MEDIA_EXTENSIONS = frozenset(
    {
        # Audio formats
        ".aac",
        ".ac3",
        ".aif",
        ".aiff",
        ".alac",
        ".amr",
        ".ape",
        ".au",
        ".caf",
        ".dts",
        ".eac3",
        ".flac",
        ".m4a",
        ".m4b",
        ".mka",
        ".mp2",
        ".mp3",
        ".mpa",
        ".mpc",
        ".oga",
        ".ogg",
        ".opus",
        ".ra",
        ".spx",
        ".tta",
        ".voc",
        ".wav",
        ".wma",
        ".wv",
        # Video / container formats
        ".3g2",
        ".3gp",
        ".asf",
        ".avi",
        ".divx",
        ".f4v",
        ".flv",
        ".m2ts",
        ".m4v",
        ".mkv",
        ".mov",
        ".mp4",
        ".mpeg",
        ".mpg",
        ".mts",
        ".mxf",
        ".ogv",
        ".rm",
        ".rmvb",
        ".ts",
        ".vob",
        ".webm",
        ".wmv",
    }
)


class DecodeError(RuntimeError):
    """Raised when a media input cannot be decoded to audio."""


@dataclass(frozen=True)
class PipeWireNode:
    id: int
    serial: int | None
    media_class: str
    category: str  # "source", "sink", or "app"
    name: str
    description: str
    nick: str
    app_name: str
    media_name: str

    @property
    def target(self) -> str:
        if self.serial is not None:
            return str(self.serial)
        return self.name or str(self.id)

    @property
    def label(self) -> str:
        if self.category == "app":
            if self.app_name and self.media_name and self.media_name != self.app_name:
                return f"{self.app_name} — {self.media_name}"
            return self.app_name or self.description or self.nick or self.name
        return self.description or self.nick or self.name


@dataclass(frozen=True)
class MediaInput:
    kind: str  # "file", "url", "stdin", "pipewire"
    spec: str
    label: str
    from_directory: bool = False
    pw_target: str | None = None
    capture_sink: bool = False


def drain_stderr(stream, limit: int = STDERR_LIMIT_BYTES) -> tuple[threading.Thread, bytearray]:
    """Read a subprocess stderr stream in the background to prevent deadlocks."""
    captured = bytearray()

    def _reader() -> None:
        try:
            while True:
                chunk = stream.read(4096)
                if not chunk:
                    break
                if len(captured) < limit:
                    captured.extend(chunk[: limit - len(captured)])
        except (OSError, ValueError):
            pass

    thread = threading.Thread(target=_reader, daemon=True)
    thread.start()
    return thread, captured


def terminate_process(proc: subprocess.Popen) -> None:
    if proc.poll() is None:
        proc.terminate()
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()


def bytes_to_floats(data: bytes, little_endian: bool) -> list[float]:
    usable = len(data) - (len(data) % 4)
    if usable <= 0:
        return []
    samples = array.array("f")
    samples.frombytes(data[:usable])
    if little_endian and sys.byteorder != "little":
        samples.byteswap()
    return samples.tolist()


def query_pipewire() -> tuple[list[PipeWireNode], str | None, str | None]:
    """Return PipeWire audio capture nodes plus default source and sink names."""
    try:
        raw = subprocess.run(
            ["pw-dump"],
            check=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        ).stdout
        objects = json.loads(raw)
    except (OSError, subprocess.CalledProcessError, json.JSONDecodeError) as error:
        raise RuntimeError(f"Could not inspect PipeWire via pw-dump: {error}") from error

    default_source: str | None = None
    default_sink: str | None = None
    configured_source: str | None = None
    configured_sink: str | None = None
    nodes: list[PipeWireNode] = []

    for obj in objects:
        obj_type = obj.get("type")
        if obj_type == "PipeWire:Interface:Metadata":
            if obj.get("props", {}).get("metadata.name") != "default":
                continue
            for entry in obj.get("metadata", []):
                key = entry.get("key")
                value = entry.get("value")
                name = value.get("name") if isinstance(value, dict) else None
                if not name:
                    continue
                if key == "default.audio.source":
                    default_source = name
                elif key == "default.audio.sink":
                    default_sink = name
                elif key == "default.configured.audio.source":
                    configured_source = name
                elif key == "default.configured.audio.sink":
                    configured_sink = name
        elif obj_type == "PipeWire:Interface:Node":
            props = obj.get("info", {}).get("props", {})
            media_class = str(props.get("media.class", ""))
            if media_class in {"Audio/Source", "Audio/Source/Virtual", "Audio/Duplex"}:
                category = "source"
            elif media_class == "Audio/Sink":
                category = "sink"
            elif media_class == "Stream/Output/Audio":
                category = "app"
            else:
                continue
            serial = props.get("object.serial")
            nodes.append(
                PipeWireNode(
                    id=int(obj["id"]),
                    serial=int(serial) if serial is not None else None,
                    media_class=media_class,
                    category=category,
                    name=str(props.get("node.name", "")),
                    description=str(props.get("node.description", "")),
                    nick=str(props.get("node.nick", "")),
                    app_name=str(props.get("application.name", "")),
                    media_name=str(props.get("media.name", "")),
                )
            )

    return nodes, default_source or configured_source, default_sink or configured_sink


def format_node_line(node: PipeWireNode, is_default: bool = False) -> str:
    prefix = "[default]" if is_default else "         "
    serial_text = str(node.serial) if node.serial is not None else "-"
    suffix = f"  ({node.name})" if node.name and node.name != node.label else ""
    return f"  {prefix} serial={serial_text:<5} id={node.id:<5} {node.label}{suffix}"


def print_pipewire_sources() -> None:
    try:
        nodes, default_source, default_sink = query_pipewire()
    except RuntimeError as error:
        raise SystemExit(str(error)) from error

    sources = [node for node in nodes if node.category == "source"]
    sinks = [node for node in nodes if node.category == "sink"]
    apps = [node for node in nodes if node.category == "app"]

    print("Microphones / Inputs (default capture, or --source <target>):")
    if sources:
        for node in sources:
            print(format_node_line(node, is_default=node.name == default_source))
    else:
        print("  (none)")

    print("\nSystem Outputs / Monitors (--system, or --source <target>):")
    if sinks:
        for node in sinks:
            print(format_node_line(node, is_default=node.name == default_sink))
    else:
        print("  (none)")

    print("\nPlaying Applications (--source <app-or-serial>):")
    if apps:
        for node in apps:
            print(format_node_line(node))
    else:
        print("  (none currently playing audio)")


def resolve_pipewire_target(
    source: str | None, system: bool
) -> tuple[str | None, bool, str]:
    """Resolve a PipeWire target into (pw_record_target, capture_sink, label)."""
    if source is None:
        if system:
            return None, True, "PipeWire default system output"
        return None, False, "PipeWire default microphone"

    lowered = source.strip().lower()
    if lowered in {"", "mic", "microphone", "default"} and not system:
        return None, False, "PipeWire default microphone"
    if lowered in {"system", "monitor", "desktop"}:
        return None, True, "PipeWire default system output"

    try:
        nodes, _, _ = query_pipewire()
    except RuntimeError:
        # pw-dump unavailable; fall back to passing the target directly to pw-record.
        kind = "system output" if system else "source"
        return source, system, f"PipeWire {kind} '{source}'"

    def pick_matches(candidates: list[PipeWireNode]) -> list[PipeWireNode]:
        if system:
            sink_only = [node for node in candidates if node.category == "sink"]
            if sink_only:
                return sink_only
        return candidates

    exact_id_or_name = [
        node
        for node in nodes
        if source == node.name
        or source == str(node.id)
        or (node.serial is not None and source == str(node.serial))
    ]
    matches = pick_matches(exact_id_or_name)

    if not matches:
        exact_ci = [
            node
            for node in nodes
            if lowered
            in {
                node.name.lower(),
                node.app_name.lower(),
                node.description.lower(),
                node.nick.lower(),
            }
        ]
        matches = pick_matches(exact_ci)

    if not matches:
        substring = [
            node
            for node in nodes
            if any(
                lowered in field.lower()
                for field in (
                    node.name,
                    node.app_name,
                    node.description,
                    node.nick,
                    node.media_name,
                )
                if field
            )
        ]
        matches = pick_matches(substring)

    if not matches:
        raise SystemExit(
            f"No PipeWire audio target matched '{source}'. "
            "Run with --list-sources to see available targets."
        )

    if len(matches) > 1:
        listing = "\n".join(
            f"  serial={node.serial} id={node.id} [{node.media_class}] {node.label} ({node.name})"
            for node in matches
        )
        has_sink = any(node.category == "sink" for node in matches)
        hint = (
            "specify a serial, full name, or pass --system to select the output sink"
            if has_sink and not system
            else "specify a serial or full name"
        )
        raise SystemExit(
            f"Multiple PipeWire targets matched '{source}'; {hint}:\n"
            f"{listing}"
        )

    node = matches[0]
    capture_sink = system or node.category == "sink"
    label = f"PipeWire {node.media_class}: {node.label} (serial {node.target})"
    return node.target, capture_sink, label


def pipewire_audio(target: str | None, capture_sink: bool, chunk_seconds: float):
    """Capture raw PipeWire audio without temporary files, including during inference."""
    command = [
        "pw-record",
        "--raw",
        "--format",
        "f32",
        "--rate",
        str(SAMPLE_RATE),
        "--channels",
        "1",
    ]
    if capture_sink:
        command.extend(["-P", "stream.capture.sink=true"])
    if target is not None:
        command.extend(["--target", target])
    command.append("-")

    chunk_bytes = round(chunk_seconds * SAMPLE_RATE) * 4
    chunks: queue.Queue[bytes] = queue.Queue(maxsize=12)
    stopped = threading.Event()
    failures: list[str] = []

    with subprocess.Popen(
        command,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    ) as recorder:
        assert recorder.stdout is not None
        assert recorder.stderr is not None
        stderr_thread, stderr_buf = drain_stderr(recorder.stderr)

        def capture() -> None:
            try:
                while not stopped.is_set():
                    data = recorder.stdout.read(chunk_bytes)
                    if not data:
                        break
                    try:
                        chunks.put_nowait(data)
                    except queue.Full:
                        failures.append(
                            "Transcription cannot keep up with live audio capture; "
                            "try a faster model or device, or increase --chunk-seconds."
                        )
                        break
                if not stopped.is_set() and not failures:
                    failures.append("PipeWire audio capture stopped unexpectedly.")
            except (OSError, ValueError) as error:
                if not stopped.is_set():
                    failures.append(f"PipeWire audio capture failed: {error}")
            finally:
                stopped.set()

        reader = threading.Thread(target=capture, daemon=True)
        reader.start()
        try:
            while True:
                if stopped.is_set() and chunks.empty():
                    stderr_thread.join(timeout=1)
                    detail = stderr_buf.decode("utf-8", errors="replace").strip()
                    message = failures[0] if failures else "PipeWire capture stopped."
                    if detail:
                        message = f"{message}\n{detail}"
                    raise SystemExit(message)
                try:
                    data = chunks.get(timeout=0.2)
                except queue.Empty:
                    continue
                # pw-record emits native-endian float32 samples in raw mode.
                samples = bytes_to_floats(data, little_endian=False)
                if samples:
                    yield samples
        finally:
            stopped.set()
            terminate_process(recorder)
            reader.join(timeout=5)
            stderr_thread.join(timeout=2)


def ffmpeg_safe_path(path: Path) -> str:
    text = str(path)
    if text.startswith("-") or (":" in text and not text.startswith(("/", "./", "../"))):
        return f"./{text}"
    return text


def discover_directory_media(directory: Path) -> list[Path]:
    found: list[Path] = []
    for root, dirs, files in os.walk(directory):
        dirs[:] = sorted(name for name in dirs if not name.startswith("."))
        for filename in sorted(files):
            if filename.startswith("."):
                continue
            candidate = Path(root) / filename
            if candidate.suffix.lower() in MEDIA_EXTENSIONS:
                found.append(candidate)
    return found


def expand_inputs(
    raw_inputs: list[str], source: str | None, system: bool
) -> list[MediaInput]:
    if not raw_inputs:
        pw_target, capture_sink, label = resolve_pipewire_target(source, system)
        return [
            MediaInput(
                kind="pipewire",
                spec=label,
                label=label,
                pw_target=pw_target,
                capture_sink=capture_sink,
            )
        ]

    resolved: list[MediaInput] = []
    for raw in raw_inputs:
        if raw == "-":
            resolved.append(MediaInput(kind="stdin", spec="pipe:0", label="stdin"))
            continue

        lowered = raw.lower()
        if lowered.startswith(("pw:", "pipewire:")):
            target_text = raw.split(":", 1)[1]
            pw_target, capture_sink, label = resolve_pipewire_target(
                target_text or None, system=False
            )
            resolved.append(
                MediaInput(
                    kind="pipewire",
                    spec=label,
                    label=label,
                    pw_target=pw_target,
                    capture_sink=capture_sink,
                )
            )
            continue

        if lowered.startswith("file://"):
            parsed = urlparse(raw)
            local_path = Path(unquote(parsed.path))
        elif URL_SCHEME_RE.match(raw):
            resolved.append(MediaInput(kind="url", spec=raw, label=raw))
            continue
        else:
            local_path = Path(raw).expanduser()

        if local_path.is_dir():
            media_files = discover_directory_media(local_path)
            if not media_files:
                raise SystemExit(f"No media files found in directory: {local_path}")
            for media_file in media_files:
                resolved.append(
                    MediaInput(
                        kind="file",
                        spec=ffmpeg_safe_path(media_file),
                        label=str(media_file),
                        from_directory=True,
                    )
                )
        elif local_path.exists():
            resolved.append(
                MediaInput(
                    kind="file",
                    spec=ffmpeg_safe_path(local_path),
                    label=str(local_path),
                )
            )
        else:
            raise SystemExit(f"Input does not exist: {raw}")

    return resolved


def stream_ffmpeg_chunks(
    ffmpeg_input: str,
    chunk_seconds: float,
    stdin_stream=None,
):
    """Stream-decode any ffmpeg-supported media into 16kHz mono float32 chunks."""
    command = [
        "ffmpeg",
        "-nostdin",
        "-v",
        "error",
        "-i",
        ffmpeg_input,
        "-vn",
        "-sn",
        "-dn",
        "-f",
        "f32le",
        "-ac",
        "1",
        "-ar",
        str(SAMPLE_RATE),
        "pipe:1",
    ]
    chunk_bytes = round(chunk_seconds * SAMPLE_RATE) * 4

    with subprocess.Popen(
        command,
        stdin=stdin_stream if stdin_stream is not None else subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    ) as proc:
        assert proc.stdout is not None
        assert proc.stderr is not None
        stderr_thread, stderr_buf = drain_stderr(proc.stderr)
        aborted = True
        try:
            while True:
                data = proc.stdout.read(chunk_bytes)
                if not data:
                    break
                samples = bytes_to_floats(data, little_endian=True)
                if samples:
                    yield samples
            aborted = False
        finally:
            if aborted:
                terminate_process(proc)
            else:
                proc.wait()
            stderr_thread.join(timeout=2)

        if not aborted and proc.returncode != 0:
            detail = stderr_buf.decode("utf-8", errors="replace").strip()
            raise DecodeError(detail or f"ffmpeg exited with status {proc.returncode}")


def stream_ytdlp_chunks(url: str, chunk_seconds: float):
    """Download/stream web media via yt-dlp and decode through ffmpeg."""
    ytdlp_cmd = [
        "yt-dlp",
        "--quiet",
        "--no-warnings",
        "--no-playlist",
        "-f",
        "bestaudio/best",
        "-o",
        "-",
        url,
    ]
    ffmpeg_cmd = [
        "ffmpeg",
        "-nostdin",
        "-v",
        "error",
        "-i",
        "pipe:0",
        "-vn",
        "-sn",
        "-dn",
        "-f",
        "f32le",
        "-ac",
        "1",
        "-ar",
        str(SAMPLE_RATE),
        "pipe:1",
    ]
    chunk_bytes = round(chunk_seconds * SAMPLE_RATE) * 4

    with subprocess.Popen(
        ytdlp_cmd,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    ) as ytdlp:
        assert ytdlp.stdout is not None
        assert ytdlp.stderr is not None
        ytdlp_stderr_thread, ytdlp_stderr_buf = drain_stderr(ytdlp.stderr)
        aborted = True
        ffmpeg_rc = 0
        ffmpeg_detail = ""
        try:
            with subprocess.Popen(
                ffmpeg_cmd,
                stdin=ytdlp.stdout,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            ) as ffmpeg:
                # Let yt-dlp receive SIGPIPE if ffmpeg exits early.
                ytdlp.stdout.close()
                assert ffmpeg.stdout is not None
                assert ffmpeg.stderr is not None
                ffmpeg_stderr_thread, ffmpeg_stderr_buf = drain_stderr(ffmpeg.stderr)
                try:
                    while True:
                        data = ffmpeg.stdout.read(chunk_bytes)
                        if not data:
                            break
                        samples = bytes_to_floats(data, little_endian=True)
                        if samples:
                            yield samples
                    aborted = False
                finally:
                    if aborted:
                        terminate_process(ffmpeg)
                    else:
                        ffmpeg.wait()
                    ffmpeg_stderr_thread.join(timeout=2)
                    ffmpeg_rc = ffmpeg.returncode or 0
                    ffmpeg_detail = ffmpeg_stderr_buf.decode(
                        "utf-8", errors="replace"
                    ).strip()
        finally:
            if aborted:
                terminate_process(ytdlp)
            else:
                ytdlp.wait()
            ytdlp_stderr_thread.join(timeout=2)

        if not aborted and (ytdlp.returncode != 0 or ffmpeg_rc != 0):
            ytdlp_detail = ytdlp_stderr_buf.decode("utf-8", errors="replace").strip()
            detail = ytdlp_detail or ffmpeg_detail
            raise DecodeError(
                detail
                or f"yt-dlp/ffmpeg exited with status {ytdlp.returncode}/{ffmpeg_rc}"
            )


def media_audio(item: MediaInput, chunk_seconds: float):
    if item.kind == "pipewire":
        yield from pipewire_audio(item.pw_target, item.capture_sink, chunk_seconds)
        return
    if item.kind == "stdin":
        yield from stream_ffmpeg_chunks(
            "pipe:0", chunk_seconds, stdin_stream=sys.stdin.buffer
        )
        return
    if item.kind == "file":
        yield from stream_ffmpeg_chunks(item.spec, chunk_seconds)
        return

    # URL / network stream: try direct ffmpeg first, then fall back to yt-dlp for web pages.
    emitted_any = False
    try:
        for samples in stream_ffmpeg_chunks(item.spec, chunk_seconds):
            emitted_any = True
            yield samples
    except DecodeError:
        if (
            not emitted_any
            and item.spec.lower().startswith(("http://", "https://"))
            and shutil.which("yt-dlp") is not None
        ):
            print(
                f"Direct ffmpeg decode failed; trying yt-dlp for {item.label}...",
                file=sys.stderr,
                flush=True,
            )
            yield from stream_ytdlp_chunks(item.spec, chunk_seconds)
            return
        raise


def positive_seconds(value: str) -> float:
    seconds = float(value)
    if not 0.1 <= seconds <= 300:
        raise argparse.ArgumentTypeError(
            "chunk duration must be between 0.1 and 300 seconds"
        )
    return seconds


def language_token(language: str) -> str | None:
    if language == "auto":
        return None
    if language.startswith("<|") and language.endswith("|>"):
        return language
    return f"<|{language}|>"


def load_pipeline(model: str, device: str, words: bool):
    import openvino_genai as ov_genai
    from huggingface_hub import snapshot_download
    from openvino import Core

    devices = Core().available_devices
    if device.startswith("NPU") and not any(
        available_device.startswith("NPU") for available_device in devices
    ):
        available = ", ".join(devices) or "none"
        raise SystemExit(
            f"OpenVINO cannot see the NPU (available devices: {available})"
        )

    cache_root = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache"))
    model_cache_name = model.replace("/", "--").lower()
    compile_cache = cache_root / "openvino" / "speech-to-text" / model_cache_name
    compile_cache.mkdir(parents=True, exist_ok=True)

    print(f"Downloading/checking {model}...", file=sys.stderr, flush=True)
    model_path = snapshot_download(repo_id=model)
    print(
        f"Compiling {model} on {device} "
        "(the first NPU run may take a few minutes)...",
        file=sys.stderr,
        flush=True,
    )
    pipeline_options: dict[str, object] = {
        "CACHE_DIR": str(compile_cache),
        "word_timestamps": words,
    }
    # OpenVINO GenAI 2026.2 exposes Whisper through WhisperPipeline. The
    # generic ASRPipeline API was only added in 2026.3.
    return ov_genai.WhisperPipeline(model_path, device, **pipeline_options)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Transcribe any media input (audio/video files, directories, URLs/streams, "
            "stdin '-', or PipeWire microphone/system/app audio) with OpenVINO Whisper."
        )
    )
    parser.add_argument(
        "inputs",
        nargs="*",
        help=(
            "media files, directories, URLs/streams, '-' for stdin, or 'pw:<target>' "
            "(omit to capture live PipeWire audio)"
        ),
    )
    parser.add_argument(
        "--log-file",
        type=Path,
        default=None,
        help="optional file to append transcripts to in addition to stdout",
    )
    parser.add_argument(
        "--system",
        "--monitor",
        dest="system",
        action="store_true",
        help="capture PipeWire system/desktop audio output (sink monitor) instead of microphone",
    )
    parser.add_argument(
        "--source",
        help=(
            "PipeWire capture target: microphone, system output sink, or playing app "
            "(node name, serial, ID, or description; also 'mic' or 'system')"
        ),
    )
    parser.add_argument(
        "--list-sources",
        action="store_true",
        help="list available PipeWire microphones, system outputs, and playing apps, then exit",
    )
    parser.add_argument(
        "--chunk-seconds",
        type=positive_seconds,
        default=None,
        help=(
            f"audio duration per transcription chunk (default: {DEFAULT_LIVE_CHUNK_SECONDS:g}s "
            f"for live PipeWire capture, {DEFAULT_MEDIA_CHUNK_SECONDS:g}s for media inputs)"
        ),
    )
    parser.add_argument(
        "--device",
        default=os.environ.get("OPENVINO_STT_DEVICE", "NPU"),
        help="OpenVINO device (default: NPU)",
    )
    parser.add_argument(
        "--model",
        default=os.environ.get("OPENVINO_STT_MODEL", DEFAULT_MODEL),
        help=f"Hugging Face model ID (default: {DEFAULT_MODEL})",
    )
    parser.add_argument(
        "--language",
        default="auto",
        help="language code such as en or zh (default: auto-detect)",
    )
    parser.add_argument(
        "--translate",
        action="store_true",
        help="translate speech to English instead of transcribing it",
    )
    parser.add_argument(
        "--timestamps",
        action="store_true",
        help="print segment timestamps after the transcript",
    )
    parser.add_argument(
        "--words",
        action="store_true",
        help="print word-level timestamps after the transcript",
    )

    args = parser.parse_args(argv)
    if args.inputs and (args.source is not None or args.system):
        parser.error(
            "cannot combine positional inputs with --source or --system; "
            "use 'pw:<target>' inside inputs instead"
        )
    if args.inputs.count("-") > 1:
        parser.error("standard input '-' can only be specified once")
    return args


def main(argv: list[str] | None = None) -> None:
    args = parse_args(argv)
    if args.list_sources:
        print_pipewire_sources()
        return

    plan = expand_inputs(args.inputs, args.source, args.system)

    if args.log_file is not None:
        try:
            log_cm = args.log_file.expanduser().open("a", encoding="utf-8", buffering=1)
        except OSError as error:
            raise SystemExit(
                f"Cannot open log file {args.log_file}: {error}"
            ) from error
    else:
        log_cm = contextlib.nullcontext(None)

    pipe = load_pipeline(args.model, args.device, args.words)
    config = pipe.get_generation_config()
    config.task = "translate" if args.translate else "transcribe"
    config.return_timestamps = args.timestamps or args.words
    config.word_timestamps = args.words
    language = language_token(args.language)
    if language is not None:
        config.language = language

    multiple = len(plan) > 1
    had_explicit_failure = False
    had_any_error = False
    decoded_any_input = False

    try:
        with log_cm as log:
            def emit(text: str, *, allow_empty: bool = False) -> None:
                if text or allow_empty:
                    print(text, flush=True)
                    if log is not None:
                        print(text, file=log, flush=True)

            for index, item in enumerate(plan):
                chunk_seconds = (
                    args.chunk_seconds
                    if args.chunk_seconds is not None
                    else (
                        DEFAULT_LIVE_CHUNK_SECONDS
                        if item.kind == "pipewire"
                        else DEFAULT_MEDIA_CHUNK_SECONDS
                    )
                )
                print(
                    f"Transcribing {item.label}...",
                    file=sys.stderr,
                    flush=True,
                )
                if multiple:
                    if index > 0:
                        emit("", allow_empty=True)
                    emit(f"==> {item.label} <==")

                audio = media_audio(item, chunk_seconds)
                offset = 0.0
                got_samples = False
                try:
                    for samples in audio:
                        got_samples = True
                        result = pipe.generate(samples, config)
                        if result.texts:
                            emit(result.texts[0].strip())
                        if args.timestamps and result.chunks:
                            for chunk in result.chunks:
                                emit(
                                    f"[{offset + chunk.start_ts:8.2f} - "
                                    f"{offset + chunk.end_ts:8.2f}] {chunk.text.strip()}"
                                )
                        if args.words and result.words:
                            for word in result.words:
                                emit(
                                    f"[{offset + word.start_ts:8.2f} - "
                                    f"{offset + word.end_ts:8.2f}] {word.word.strip()}"
                                )
                        offset += len(samples) / SAMPLE_RATE
                except DecodeError as error:
                    had_any_error = True
                    if not multiple and not item.from_directory:
                        raise SystemExit(
                            f"Could not decode {item.label}: {error}"
                        ) from error
                    print(
                        f"Skipping {item.label}: {error}",
                        file=sys.stderr,
                        flush=True,
                    )
                    if not item.from_directory:
                        had_explicit_failure = True
                else:
                    if got_samples:
                        decoded_any_input = True
                    else:
                        print(
                            f"Warning: no audio samples decoded from {item.label}.",
                            file=sys.stderr,
                            flush=True,
                        )
                finally:
                    audio.close()
    except KeyboardInterrupt:
        print("\nStopped transcription.", file=sys.stderr, flush=True)

    if had_explicit_failure or (had_any_error and not decoded_any_input):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
