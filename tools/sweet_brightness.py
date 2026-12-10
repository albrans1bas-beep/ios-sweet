"""Shared brightness rule for framebuffer and screenshot samples."""


def is_lit(red, green, blue):
    """A pixel is lit when its mean RGB channel value is at least eight."""
    return red + green + blue >= 24
