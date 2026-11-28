"""Build the CUDA video path for an eligible editor camera export."""


def build_cuda_overlay(command, spec):
    """Keep gameplay frames on the CUDA device from decode through encode."""
    command = list(command)
    if command.count('-c:v') != 1 or command[command.index('-c:v') + 1] != 'h264_nvenc':
        return None
    if command.count('-pix_fmt') > 1 or (
            '-pix_fmt' in command and command[command.index('-pix_fmt') + 1] != 'yuv420p'):
        return None
    if command.count('-bsf:v') > 1 or (
            '-bsf:v' in command
            and not command[command.index('-bsf:v') + 1].startswith('h264_metadata=')):
        return None

    camera = (
        f'[{spec.camera_index}:v:0]setpts=PTS-STARTPTS,format=rgba,'
        f'scale={spec.box_width}:{spec.box_height}:force_original_aspect_ratio=decrease,'
        f'format=rgba,pad={spec.box_width}:{spec.box_height}:(ow-iw)/2:(oh-ih)/2:color=black,'
        'setsar=1'
    )
    # overlay_cuda rounds x down and works on 4:2:0 chroma blocks. Transparent
    # padding keeps the fitted image and its black bars at the original pixels.
    x_offset, y_offset = spec.x % 2, spec.y % 2
    padded_width, padded_height = spec.box_width + x_offset, spec.box_height + y_offset
    padded_width += padded_width % 2
    padded_height += padded_height % 2
    base_chain = ''
    base_label = '[0:v:0]'
    surface_alignment = 16
    if x_offset or y_offset or padded_width != spec.box_width or padded_height != spec.box_height:
        camera += (
            f',pad={padded_width}:{padded_height}:{x_offset}:{y_offset}:color=0x00000000,'
            'format=rgba,format=yuva420p'
        )
        base_label = '[fthr_cuda_base]'
        base_chain = f'[0:v:0]scale_cuda=format=yuv420p{base_label}'
        surface_alignment = 32
    else:
        camera += ',format=nv12'
    graph = ';'.join(part for part in (
        base_chain, camera + ',hwupload[fthr_cuda_camera]',
        f'{base_label}[fthr_cuda_camera]overlay_cuda={spec.x - x_offset}:{spec.y - y_offset}:'
        'eval=init:eof_action=repeat:shortest=0[fthr_overlay_edit_0]',
    ) if part)
    command = spec.with_graph(command, graph)

    # Keep the native H.264 decoder's edit-list/preroll timestamps while
    # delegating decoding to CUDA. The named device also backs the camera upload.
    source_input = command.index('-i')
    command[source_input:source_input] = [
        '-init_hw_device', 'cuda=fthr_overlay', '-filter_hw_device', 'fthr_overlay',
        '-hwaccel', 'cuda', '-hwaccel_device', 'fthr_overlay', '-hwaccel_output_format', 'cuda',
    ]
    if '-pix_fmt' in command:
        command[command.index('-pix_fmt') + 1] = 'cuda'
    else:
        command[-1:-1] = ['-pix_fmt', 'cuda']

    # NVENC can encode the aligned CUDA surface. Preserve the display canvas
    # in H.264 metadata and leave the original SDR options in the same filter.
    crop_right = -spec.width % surface_alignment
    crop_bottom = -spec.height % surface_alignment
    if crop_right or crop_bottom:
        crop = f'crop_right={crop_right}:crop_bottom={crop_bottom}'
        if '-bsf:v' in command:
            command[command.index('-bsf:v') + 1] += ':' + crop
        else:
            command[-1:-1] = ['-bsf:v', 'h264_metadata=' + crop]
    return command
