from .inspection import MediaInfo

OUTPUT_FRAME_RATE = 30
# Shorts are delivered as 8-bit SDR in BT.709. Encoder colour options leave an untagged source untagged, so
# the frames themselves carry the tags into libx264.
BT709_TAGS = "setparams=color_primaries=bt709:color_trc=bt709:colorspace=bt709:range=tv"
# PQ/HLG pictures shown as SDR look grey and flat, so HDR sources are tone-mapped to BT.709 first.
HDR_TO_SDR = (
    "zscale=t=linear:npl=100",
    "format=gbrpf32le",
    "zscale=p=bt709",
    "tonemap=tonemap=hable:desat=0",
    "zscale=t=bt709:m=bt709:r=tv",
)
SOURCE_PAD = "[0:v]"


def sdr_steps(media: MediaInfo) -> tuple[str, ...]:
    return HDR_TO_SDR if media.hdr else ()


def conform_source(graph: str, steps: tuple[str, ...]) -> str:
    """Runs `steps` on the source picture before anything else in a filter graph that reads it once."""
    if not steps:
        return graph
    if graph.count(SOURCE_PAD) != 1:
        raise ValueError("A render graph must read the source picture exactly once")
    return graph.replace(SOURCE_PAD, f"{SOURCE_PAD}{','.join(steps)},", 1)


def delivery_steps(media: MediaInfo) -> tuple[str, ...]:
    """Constant frame rate first, so a variable-rate source keeps its sound in step, then SDR in 8-bit 4:2:0."""
    return (f"fps={OUTPUT_FRAME_RATE}", *sdr_steps(media), "format=yuv420p", BT709_TAGS)
