"""Closed vocabulary for on-disk support diagnostics. Unknown keys and free text are omitted."""

import math
import re
from collections.abc import Mapping

SUBSYSTEMS = frozenset("""
application audio capture clip_save diagnostics encoder engine export hardware library playback
recording replay_memory storage ui upload
""".split())

EVENTS = frozenset("""
adapter_topology_resolved amf_boundary_failed application_audio_initialized
application_audio_snapshot audio_failed audio_health_snapshot audio_init_failed audio_initialized
audio_preparation_timeout audio_probe_failed audio_sources_discovered automatic_restart
backend_error backend_fallback backend_stalled backend_starting settings_load_failed
camera_overlay_stage_completed cancelled capture_dynamic_range_changed capture_health_snapshot
close_requested command_rejected command_submitted completed configuration_activated
continuity_corrections_in_clip crop_stage_completed decoder_failed decoder_initialized
directory_change_failed drag_handoff duration_adapted duration_confirmed
duration_limited_to_replay dxgi_cadence_timer_disabled dxgi_cadence_timer_initialized
dxgi_game_focus_changed dxgi_game_fresh_image_ready dxgi_game_gate_failed dxgi_game_masked_pixels
dxgi_recent_evidence editor_controls_ready editor_metadata_completed editor_open_requested
editor_shell_painted encoder_finalize_failed end_of_media endpoint_discovery_completed
endpoint_discovery_failed engine_accepted failed failure_recovered failure_reported
finalization_completed finalization_failed finalizing game_monitor_verified
gpu_preview_unavailable handshake_completed handshake_timeout hdr_backend_redirect
hdr_tone_mapped_to_sdr health_snapshot health_transition hybrid_bgra_downscale
image_overlay_stage_completed init_failed initialization_failed keyboard_overlay_stage_completed
library_root_unavailable library_scan_unavailable lifecycle_state manual_recording_finalized
media_request_failed media_requested metadata_validation_completed microphone_initialized
monitor_selection_failed monitor_selection_resolved mux_completed native_event_parse_failed
native_mux_completed optional_finalization_worker_completed overlay_render_started pause_requested
paused pipeline_stall_detected play_requested playback_validation player_created player_destroyed
player_ready playing post_processing_planned post_roll_cancelled pre_mux_av_timeline
preload_requested preload_taken preparing presentation_timing_normalization_failed
presentation_timing_normalized previous_session_unclean process_exited process_failed
process_started readiness_failed readiness_stalled recovery_attempt_failed
recovery_candidate_opened recovery_completed recovery_dimensions_observed recovery_failed
recovery_metadata_failed recovery_not_started recovery_started render_performance_summary
report_export_cancelled report_export_failed report_exported requested ring_memory_exhausted
ring_selection_completed ring_selection_failed runtime_failed save_duration_classified save_failed
save_finalized save_queue_rejected save_rejected save_requested save_slow saved_clip_upsert_failed
saved_clip_upserted scan_batch_published scan_cancelled scan_completed scan_started seek
session_correlated session_ended session_started settings_path_invalid size_retry
snapshot_collected snapshot_failed snapshot_memory_rejected source_timeline_inconclusive
source_timeline_rejected stale_finalization_discarded stale_scan_batch_discarded
stale_thumbnail_result_discarded start_failed start_requested startup_display_snapshot
startup_failed startup_storage_failed stopped system_audio_initialized
system_audio_recovery_attempt system_audio_recovery_progress system_audio_terminal_failure
terminal texture_contract_rejected thumbnail_cache_maintenance_failed thumbnail_generation_failed
thumbnail_health_snapshot thumbnail_unavailable viewer_import_failed wgc_cadence_timer_initialized
wgc_frame_pool_recreate_failed wgc_frame_pool_recreated wgc_game_focus_changed
wgc_game_gate_failed wgc_game_source_stalled wgc_hybrid_readback_initialized
wgc_monitor_reconfiguration_required wgc_update_interval wgc_window_first_valid_frame_after_resume
wgc_window_paused wgc_window_restore_warmup window_geometry_persist_failed
window_geometry_restored window_screen_changed window_source_identity_lost
""".split())

NUMBERS = frozenset("""
invalid_json settings_preserved persistence_blocked win32_error_decimal monitor_status
unattributed_active_sessions snapshot_identity_fallbacks unresolved_active_processes replay_qpc_100ns
1 17_64 257_plus 2_4 5_16 65_256 accepted_file_count accepted_source_fps
accepted_source_frame_delta accumulated_frames acquire_end_qpc acquire_hresult acquire_loop_recent
acquire_start_qpc acquired active active_groups active_height active_instances
active_native_endpoint_count active_scan_workers active_session_processes active_thumbnail_workers
active_width active_workers actual_channels actual_sample_rate actual_video_presentation_seconds
adapter_count adapter_ram_reported_bytes admitted_source_count api_completion_recent
application_audio_tracks_enabled asynchronous attempt attempts audio_enabled
audio_prepare_timed_out audio_ready audio_track_count available_physical_bytes
available_source_count avg_process_ms bitrate_kbps bottom bounded_sample_limit cache_entry_count
cancelled candidate_count candidate_file_count candidate_media_count candidate_video_count
canvas_height canvas_width capture_buffer_duration_100ns capture_buffer_frames capture_cursor
capture_generation capture_health_flags capture_height capture_recovery_attempts
capture_recovery_failures capture_restart_count capture_width channel_rms_left channel_rms_right
channels chunks clean clip_relative_time_ms clipping_ratio clipping_samples
completed_diagnostic_jobs completed_thumbnail_jobs configured_input_gain content_sample_errors
content_sample_max_call_ns content_sample_sequence content_samples_busy content_samples_completed
content_samples_queued content_samples_skipped conversion_avg_ms conversion_count
conversion_failures conversion_p95_ms conversion_total_ms converted_frames correction_frames
correction_ms correction_qpc_100ns crop_enabled cumulative_signed_correction_frames current_height
current_width dc_offset decoded_duration_ms decoded_frame_count default_100ns delivery_fps
device_fallback device_pixel_ratio diagnostic_candidate directories_visited discontinuities
discontinuity_count dropped dropped_blocks duplicate_file_count duplicate_frame_observations
dxgi_acquire_success_fps dxgi_acquire_successes dxgi_acquire_timeouts dxgi_acquire_wait_ms
dxgi_coalesced_extra_frames dxgi_held_presentations dxgi_processing_budget_us
dxgi_replay_cache_armed dxgi_resampled_presentations dxgi_skipped_capture_slots effective_100ns
effective_seconds elapsed_ms encode_failures encoded_output_delta encoded_output_fps
encoded_packets encoder_diagnostics_observed encoder_errors encoder_has_pending_work
encoder_height encoder_idle encoder_input_fps encoder_pending_resources encoder_queue_capacity
encoder_queue_depth encoder_restart_count encoder_submission_delta encoder_submissions
encoder_width engine_process_start_count entries_seen event_count excluded_groups exit_code
expected_duration_ms expected_qpc_100ns failed finalize_failures finite_samples
first_frame_latency_ms first_packet_timestamp_100ns focus_gated foreground_match format fps
frame_age_avg_ms frame_age_p95_ms frames frames_acquired frames_dropped frames_received
frames_routed_to_software frames_submitted full_scan fullscreen generation generation_continuous
geometry_recovered gpu_effects_enabled graceful hard_discontinuity_recovery_count has_audio
has_real_frame height high_part high_resolution_create_error history_retained hresult
idle_evidence imported_media_count inaccessible_entry_count inactive_groups index inf_samples
internal_channels internal_sample_rate interval_dxgi_acquire_successes
interval_dxgi_acquire_timeouts interval_dxgi_coalesced_extra_frames
interval_dxgi_held_presentations interval_dxgi_skipped_capture_slots interval_generation_resets
interval_pacing_drops interval_pointer_only_frames interval_recovery_attempts
interval_wgc_missed_output_deadlines invalid_frames keep_system_audio_backup kept_duration_seconds
largest_gap_100ns largest_no_packet_gap_100ns last_acquired_age_ms last_capture_hresult
last_dxgi_completed_qpc last_encoded_output_age_ms last_encoder_submission_age_ms
last_packet_timestamp_100ns last_present_qpc last_presentation_qpc last_process_ms
last_replay_ring_insertion_age_ms last_source_qpc late latest_video_pts_ms launch_obs_game_capture
left legacy_endpoint_count legacy_scan_ok library_refresh_ms logical_dpi logical_processor_count
low_part luma_mean luma_variance manifest_rebound materialized_card_count max_drift_samples
max_packet_processing_duration_100ns max_process_ms max_queue_depth max_single_frames maximized
maximum_correction_density_1s_corrected_frames maximum_correction_density_1s_event_count
maximum_correction_density_250ms_corrected_frames maximum_correction_density_250ms_event_count
media_process_active media_process_peak media_ready metadata_available metadata_cache_entries
metadata_jobs metadata_validation_ms mic_corrections_inside_clip mic_duration mic_end_pts
mic_end_relative_to_window mic_end_relative_to_window_ms mic_events_overwritten mic_first_pts
mic_inserted_frames_inside_clip mic_last_pts mic_skipped_frames_inside_clip
mic_start_relative_to_window mic_start_relative_to_window_ms monitor_running nan_samples
native_endpoint_count native_error_signed native_error_unsigned native_frame_available
native_presentation_observable native_scan_ok near_silence_ratio near_silence_samples
neutral_native_bypass_frames no_packet_intervals normal_clip_seconds normal_jitter_absorbed_count
obs_game_capture observation_interval_ms operation_id ordinary_create_error os_build output_exists
output_index output_size_bytes p95_us p99_us pacing_accepted pacing_drop_frames pacing_rejected
packet_count packet_processing_at_or_above_buffer_duration_count packet_qpc_100ns
paint_avg_interval_ms paint_p95_interval_ms painted_unique_frames pause_ms paused peak pending
per_monitor per_monitor_v2 persist_required playback_clock_ms pointer_only pointer_only_frames
pointer_only_recent pool_height pool_width pre_admission_evicted_blocks pre_mux_av_end_delta_ms
pre_mux_av_start_delta_ms pre_mux_mic_av_end_delta_ms pre_mux_mic_av_start_delta_ms
pre_mux_system_av_end_delta_ms pre_mux_system_av_start_delta_ms preloaded present
presentation_gap_qpc preview_generation primary probe_elapsed_ms process_generation
process_memory_bytes processed processing_avg_ms processing_count processing_failures
processing_p95_ms processing_time_fallback_packets processing_total_ms raw_source_frame_delta
ready record_count refresh_hz regressing_timestamps rejected_packets release_attempted
release_hresult repeated_paint_calls repeated_timestamps replaced replay_duration_seconds
replay_ring_fps replay_ring_insertions replay_ring_rejections replay_ring_reset requested_100ns
requested_channels requested_duration_seconds requested_sample_rate requested_seconds
resampler_correction_count restart_count right rms root_count samples save_request_id
segment_count selected_window_end_qpc selected_window_end_qpc_100ns selected_window_start_qpc
selected_window_start_qpc_100ns separate_audio_enabled signed_total_frames silent_packet_count
sink_fps skipped_input_frames skipped_reparse_point_count software_bypass_count
software_preview_enabled source_count source_fps source_generation source_height
source_limit_rejections source_ordinal source_timestamp_samples source_width
stale_frame_observations stale_results status stream_generation_preserved submitted
submitted_frames suspicious_content_streak swr_compensation_active_or_recent
synthetic_silence_frames system_audio_duration system_audio_end_pts system_audio_first_pts
system_audio_last_pts system_corrections_inside_clip system_end_relative_to_window
system_end_relative_to_window_ms system_events_overwritten system_inserted_frames_inside_clip
system_skipped_frames_inside_clip system_start_relative_to_window
system_start_relative_to_window_ms target_fps target_ms task_id thumbnail_cache_hits
thumbnail_jobs thumbnail_queue_depth thumbnail_queue_peak thumbnail_widget_cache_entries
time_since_previous_correction_ms timed_out timestamp_discontinuities timestamp_error_count
timestamp_error_packets top total_magnitude_frames total_metadata_probe_elapsed_ms
total_physical_bytes total_process_ms total_thumbnail_elapsed_ms track_count
ui_heartbeat_max_delay_ms ui_heartbeat_stalls ui_notification_ms unavailable_timestamp_packets
unresolved_process_count update_build_revision vanished_entry_count video_decode_first_pts
video_duration video_end_relative_to_window video_end_relative_to_window_ms video_first_pts
video_last_pts video_packet_count video_pts_vs_playback_clock_ms video_start_relative_to_window
video_start_relative_to_window_ms visible_card_count wait_timeout_current warning_count
watched_directory_count width window_dpi windows_error x y
""".split())


# Only these containers can carry nested values. Each child is checked again.
CONTAINERS = frozenset("""
actual_configuration adapter_topology audio_health buckets capture_dimensions capture_health
capture_resolution converter_output_signal cpu desktop_coordinates dimensions displays dpi_awareness
dxgi_output encoder_dimensions encoder_input_signal events geometry gpu_adapters hardware health
largest_mic_correction_inside_clip largest_system_correction_inside_clip library logical_available_geometry
logical_geometry memory microphone native_capture_health native_failure native_input_signal nvenc_drain os
output_resolution physical_size_estimate playback requested_configuration resampler_correction_distribution
resolution session_end silence_correction_distribution skip_correction_distribution software_preview
system_audio timings wgc_acquisition wgc_readback wgc_scale wgc_submit windows_dpi_awareness
sources transitions discovery_issues
""".split())

SECTIONS = frozenset("""
actual_configuration adapter_topology audio_health capture_health displays hardware health library
native_capture_health playback requested_configuration session_end timings
""".split())

STATES = frozenset("""
UPDATED ADDED CLOSED STARTING CONNECTED SCANNING READY DEGRADED FAILED OBSERVED RESOLVED ACTIVE
SUBMITTED QUEUED HEALTHY UNAVAILABLE PLAY_QUEUED INITIALIZING SNAPSHOTTED CANCELLED STOPPED
DISCARDED PARTIAL REQUESTED PROCESS_STARTED PREPARING COMPLETED CLOSING FULL PLAYING PROCESSING
PAUSED RECOVERING WRITTEN FINALIZING SUCCESS RUNNING SKIPPED DISABLED clean abnormal
""".split())

# These values come from the engine/UI protocol. Never accept arbitrary "identifier shaped" text.
ENUM_FIELDS = frozenset("""
state status reason outcome failure_stage monitor_failure_stage provider_state
kind source direction backend from_backend to_backend capture_backend codec actual_codec
encoder_backend actual_encoder encoder_adapter capture_adapter monitor_adapter vendor
architecture system scaling sample_format actual_sample_format internal_sample_format pixel_format
capture_mode renderer_mode scan_kind error_domain api_call symbolic_error compatibility_error
output_cadence pipeline_classification fullscreen_game_capture
""".split())
ENUM_VALUES = STATES | frozenset("""
share discord export application microphone system_audio system insert skip Windows Linux Darwin
AMD64 x86_64 arm64 ARM64 x86 NVIDIA AMD Intel auto nvenc qsv amf software ffmpeg native-nvenc
ffmpeg-qsv ffmpeg-amf h264 avc hevc av1 h264_nvenc h264_qsv h264_amf H.264 HEVC
WGC WGC_WINDOW WGC_MONITOR DXGI DXGI_OUTPUT_DUPLICATION fit stretch float32 int16 nv12 yuv420p
off on native foreground_refresh background_refresh device window desktop mixed separated
captured session_inactive provider_failed activity_gate_not_met activity_admitted admission_limit_reached
no_input_packets no_encoded_packets no_packets_in_interval probe_failed decode_failed cooldown
source_unavailable cache_write_failed ready missing_file accepted ignored failed win32 hresult
IDXGIOutputDuplication::AcquireNextFrame ERROR_SYSTEM_INTEGRITY_POLICY_VIOLATION ON_TARGET
HEALTHY none process activation capture processing storage encoding monitor
process_loopback_unsupported application_audio_manager_unavailable process_exited
process_changed_during_scan process_identity_unverified image_lookup_failed excluded
coordinator_unavailable provider_limit_reached source_registration_failed NOT_STARTED
monitor_recovered monitor_failed discovery_issue_cleared registration_issue_cleared
passed success timeout cancelled no_video incompatible duration_mismatch worker_start_failed
""".split()) | {'Error 001', 'CreateProcessW'}

VERSION = re.compile(r'[0-9]{1,6}(?:\.[0-9]{1,6}){0,4}', re.ASCII)
GPU_MODEL = re.compile(
    r'(?:NVIDIA (?:GeForce (?:GTX|RTX|GT)|RTX|Quadro [A-Z]{0,2}) ?[0-9]{3,4}'
    r'(?: Ti| SUPER| Laptop GPU| Ti Laptop GPU)?|AMD Radeon(?:\(TM\))?'
    r'(?: RX [0-9]{3,4}(?: XT| XTX|M)?| Graphics)|Intel(?:\(R\))? '
    r'(?:UHD Graphics(?: [0-9]{3})?|Arc(?:\(TM\))? [AB][0-9]{3}(?: Graphics)?))',
    re.ASCII)
CPU_MODEL = re.compile(
    r'(?:Intel64|AMD64|x86) Family [0-9]{1,3} Model [0-9]{1,3} Stepping [0-9]{1,2}, '
    r'(?:GenuineIntel|AuthenticAMD)', re.ASCII)


def safe_fields(data, *, parent='', depth=0):
    """Project a producer mapping onto the public metrics schema before persisting it."""
    if not isinstance(data, Mapping) or depth > 7:
        return {}
    result = {}
    for key, value in data.items():
        if key in NUMBERS and type(value) in (bool, float, int):
            if type(value) is int and value.bit_length() > 64:
                continue
            if type(value) is not float or math.isfinite(value):
                result[key] = value
        elif key in CONTAINERS:
            if isinstance(value, Mapping):
                result[key] = safe_fields(value, parent=key, depth=depth + 1)
            elif isinstance(value, (list, tuple)):
                result[key] = [safe_fields(row, parent=key, depth=depth + 1)
                               for row in value[:128] if isinstance(row, Mapping)]
        elif isinstance(value, str) and len(value) <= 128:
            if key in ENUM_FIELDS and value in ENUM_VALUES:
                result[key] = value
            elif (parent == 'os' and key in ('version', 'build', 'release')
                  or parent == 'gpu_adapters' and key == 'driver_version'):
                if VERSION.fullmatch(value):
                    result[key] = value
            elif parent == 'gpu_adapters' and key == 'name' and GPU_MODEL.fullmatch(value):
                result[key] = value
            elif parent == 'cpu' and key == 'model' and CPU_MODEL.fullmatch(value):
                result[key] = value
            elif key == 'native_error_hex' and re.fullmatch(r'0x[0-9a-fA-F]{8}', value):
                result[key] = value
    return result
