"""Intel Quick Sync compositing for the editor's opaque camera overlay."""

import sys


def _fit_size(width, height, camera_width, camera_height):
    # Match scale's force_original_aspect_ratio=decrease rounding.
    fit_width = (height * camera_width + camera_height // 2) // camera_height
    fit_height = (width * camera_height + camera_width // 2) // camera_width
    return min(width, fit_width), min(height, fit_height)


def _overlay(x, y, width, height):
    return (f'overlay_qsv=x={x}:y={y}:w={width}:h={height}'
            ':eof_action=repeat:shortest=0:repeatlast=1')


def build_qsv_overlay(command, spec):
    """Use QSV frames end to end for gameplay and upload the decoded camera."""
    if sys.platform != 'win32' or command.count('-c:v') != 1:
        return None
    if command[command.index('-c:v') + 1] != 'h264_qsv':
        return None
    if command.count('-pix_fmt') > 1 or (
            '-pix_fmt' in command and command[command.index('-pix_fmt') + 1] != 'yuv420p'):
        return None

    box_width, box_height = spec.box_width, spec.box_height
    if (spec.x < 0 or spec.y < 0 or spec.x + box_width > spec.width
            or spec.y + box_height > spec.height):
        return None
    width, height = _fit_size(box_width, box_height, spec.camera_width, spec.camera_height)
    if min(width, height) < 2:
        return None

    # Fit and letterbox the small camera before upload. This avoids pushing
    # two full gameplay surfaces through Intel's compositor for every frame.
    camera = (f'[{spec.camera_index}:v:0]setpts=PTS-STARTPTS,format=rgba,'
              f'scale={box_width}:{box_height}:force_original_aspect_ratio=decrease,'
              f'format=rgba,pad={box_width}:{box_height}:(ow-iw)/2:(oh-ih)/2:color=black,'
              'setsar=1')
    # NV12 uploads need even dimensions. Replicate pixels on an odd axis so
    # Quick Sync can scale back to the exact box in one composition pass.
    if box_width % 2 or box_height % 2:
        upload_width = box_width * 2 if box_width % 2 else box_width
        upload_height = box_height * 2 if box_height % 2 else box_height
        camera += f',scale={upload_width}:{upload_height}:flags=neighbor'
    filters = [camera + ',format=nv12,hwupload=extra_hw_frames=32[fthr_qsv_camera]',
               f'[0:v:0][fthr_qsv_camera]{_overlay(spec.x, spec.y, box_width, box_height)}[fthr_overlay_edit_0]']
    result = spec.with_graph(command, ';'.join(filters))
    if result is None:
        return None

    result = list(result)
    source = result.index('-i')
    if result[source + 1] != spec.source:
        return None
    if '-pix_fmt' in result:
        result[result.index('-pix_fmt') + 1] = 'qsv'
    else:
        result[-1:-1] = ['-pix_fmt', 'qsv']
    # libvpl defaults to D3D11 on Windows, whose upload pool can reject these
    # surfaces. DXVA2 keeps QSV decoding, compositing and encoding on one device.
    result[source:source] = [
        '-init_hw_device', 'qsv=fthr_qsv:hw,child_device_type=dxva2',
        '-filter_hw_device', 'fthr_qsv',
        '-hwaccel', 'qsv', '-hwaccel_device', 'fthr_qsv', '-hwaccel_output_format', 'qsv',
    ]
    return result
