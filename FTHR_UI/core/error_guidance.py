"""Recovery instructions shown alongside the original support details."""


# Keep the public error codes stable. Several different failures can share a
# code, so a caller with a more specific diagnosis can supply its own guidance.
ERROR_GUIDANCE = {
    'CAPTURE FAILED': 'FTHRClips stopped receiving usable video. Bring the game to the front, then restart capture. If it happens again, open Source and select the window or its active display again.',
    'CAPTURE UNAVAILABLE': 'FTHRClips has no video ready to save. Open Source, select the game or display you want to record, and wait for capture to start before saving again.',
    'ENGINE NOT FOUND': 'A file FTHRClips needs to record video is missing. Run the FTHRClips installer again, then reopen the app.',
    'ENGINE NOT RESPONDING': 'The recorder took too long to start. Restart capture. If this keeps happening, reopen FTHRClips and select the game or display again.',
    'ENGINE COULD NOT START': 'FTHRClips could not start the recorder. Reopen FTHRClips and select your source again. If that fails, run the installer again.',
    'ENGINE STOPPED': 'The recorder closed unexpectedly. Restart capture before saving another clip. If it stops again, export a diagnostic report for support.',
    'MANUAL RECORDING FAILED': 'FTHRClips could not finish the recording. Open your recording folder and keep any files from this session. Check the drive has free space before recording again.',
    'RECORDING COULD NOT START': 'Recording did not start. Wait until capture is ready, then start recording again. If it still fails, restart capture.',
    'RECORDING COULD NOT STOP': 'FTHRClips could not confirm the recording ended. Check the recording folder and keep any partial files. Reopen FTHRClips before starting another recording.',
    'RECORDING FOLDER UNAVAILABLE': 'FTHRClips cannot write to your recording folder. Open Settings → Clip → Folders and choose a folder you can save files in.',
    'RECORDING PATH TOO LONG': 'The recording folder name and its parent folders are too long together. Choose a shorter recording location in Settings → Clip → Folders and try again.',
    'NOT ENOUGH DISK SPACE': 'There is too little room on the recording drive. Free at least 512 MB or choose another drive in Settings → Clip → Folders, then start recording again.',
    'CLIP NOT SAVED': 'FTHRClips could not save the requested gameplay. Keep the game visible until capture is ready, then press your save shortcut again. If it keeps happening, restart capture.',
    'CLIP SAVE FAILED': 'FTHRClips could not start saving the clip. Check that your clips folder is available and has free space, then try again. You can change the folder in Settings → Clip → Folders.',
    'CLIP WAS NOT SAVED': 'FTHRClips could not confirm a finished clip. Check the clips folder and available space. Once capture is ready, use your save shortcut to make a new clip.',
    'CLIP PATH TOO LONG': 'The clip name and its folders are too long together. Choose a shorter clips folder in Settings → Clip → Folders, then save again.',
    'CLIP FINALIZATION FAILED': 'FTHRClips could not finish preparing the clip. Check your clips folder and keep any files from this save. If it happens again, export a diagnostic report for support.',
    'EXPORT FAILED': 'FTHRClips could not finish the export. Check that the original clip opens, that your edit includes some footage, and that the destination has free space. Then export again.',
    'SHARE FAILED': 'FTHRClips could not prepare the clip for sharing. Open the original clip, check that the clips drive has free space, then try sharing again.',
    'UPLOAD FAILED': 'The upload did not finish. Check your internet connection and the upload service’s file-size limit, then retry from the clip. If it fails again, test the connection in Upload Settings.',
    'UPLOAD NOT CONFIGURED': 'FTHRClips needs an upload service before it can send your clip. Open Upload Settings, install and enable an upload extension, then test the connection.',
    'UPLOAD CONNECTION FAILED': 'FTHRClips could not connect to the upload service. Check your internet connection, account details and service address in Upload Settings, then choose Test Connection again.',
    'COMPRESSION FAILED': 'FTHRClips could not prepare a smaller copy for upload. Check free space and the service’s file-size limit. If needed, export a shorter clip and upload that copy.',
    'CAPTURE BUSY': 'A recording or save is in progress. Wait for the save to finish or stop your recording before changing the source.',
    'SOURCE PICKER UNAVAILABLE': 'FTHRClips could not list capture sources. Make sure the game or display is open, then open Source again.',
    'CAPTURE REQUEST FAILED': 'FTHRClips could not use that source. Open Source, choose an open window or active display, then apply your selection.',
    'WINDOW SOURCE UNAVAILABLE': 'The selected window is unavailable. Open the game, bring it to the front, and select it again in Source.',
    'X11 MONITOR UNAVAILABLE': 'FTHRClips cannot find the selected display. Turn it on and select an active display in Source.',
    'CAPTURE NOT ALLOWED': 'Your capture rules prevent recording this source. Choose an allowed app or review your capture permissions before trying again.',
    'HIGHLIGHT UNAVAILABLE': 'FTHRClips could not mark this moment. Wait for capture to start, then mark a new highlight. If the problem continues, restart capture.',
    'SCREENSHOT FAILED': 'FTHRClips could not save the screenshot. Bring the selected source into view and try again. If it still fails, check the clips folder and its free space.',
    'AUDIO ENGINE UPDATE REQUIRED': 'This recorder cannot use the selected audio setting. Install the latest FTHRClips app and recorder together, then select the device again.',
    'SETTINGS APPLY FAILED': 'FTHRClips could not apply the change. Reopen settings, check the selected options, and try again.',
    'SETTINGS APPLY TIMED OUT': 'FTHRClips took too long to apply the settings. Reapply the change once capture is ready. If it keeps happening, restart capture.',
    'INVALID CAPTURE PRESET': 'FTHRClips could not use that preset. Select a supported resolution and quality in Clip settings, then save the preset again.',
    'STORAGE LIMIT': 'Your storage settings prevent another save. Open Storage settings, review the space used by clips and your storage limit, then try again.',
    'LIBRARY RECOVERY REQUIRED': 'FTHRClips is trying to restore the clip library. Let recovery finish before recording or changing files. If recovery stays blocked, keep your clips and export a diagnostic report.',
    'SOME CLIPS REQUIRE RECOVERY': 'FTHRClips found conflicting copies of some clips. Keep both copies while you review the affected files. You can still use the rest of your library.',
    'CLIP NOT FOUND': 'FTHRClips could not find the clip. Check whether it was moved or renamed and reopen it from its current location.',
    'COULD NOT OPEN CLIP': 'FTHRClips could not open this video. Check that the original file is still available and plays in a video player, then reopen it in FTHRClips.',
    'ORIGINAL EXPORT COULD NOT START': 'FTHRClips could not export the original video. Check that the clip opens and the destination has free space, then try again.',
    'RENAME FAILED': 'FTHRClips could not rename the clip. Close any other app using it, choose an unused file name, and try again.',
    'MERGE FAILED': 'FTHRClips could not join the clips. Check that each video opens and that the clips drive has free space, then start the merge again.',
    'MERGED CLIP NOT FOUND': 'The merged video could not be found. Check the clips folder for the finished file before merging again.',
    'MIC AUDIO FAILED': 'The clip was saved without microphone audio. In Settings → Audio, check the microphone and make a short test clip.',
    'CAMERA OVERLAY FAILED': 'The clip was saved without the camera image. Check the camera preview in Settings and try a short test clip.',
    'GAME CROP FAILED': 'The full video was saved. Open the clip to crop it, or update the capture crop for your next clip.',
    'CLIP SAVE DEFERRED': 'Your capture source changed before the clip could save. Wait for capture to start on the new source, then use the save shortcut again.',
    'CLIP STILL FINALIZING': 'FTHRClips is still preparing the clip. Wait for it to finish, then open, edit or upload it from the library.',
    'CAMERA UNAVAILABLE': 'FTHRClips could not open the camera. Close other apps using it, select the camera in Settings, and check its preview.',
    'HOTKEY SAVE FAILED': 'FTHRClips could not save the shortcut change. Open Hotkeys, set the shortcut again, and check that the change is still there after reopening FTHRClips.',
    'HOTKEY RESTORE FAILED': 'FTHRClips could not restore a saved shortcut. Open Hotkeys and assign it again. If the keys are already used, choose another combination.',
    'CLIP SAVED WITH WARNING': 'Your clip was saved, but an optional step did not finish. Play the clip in the library and check the details before sharing it.',
    'UPLOADED FILE KEPT': 'The uploaded file is still in your library. Check the upload before moving the local copy to Trash yourself.',
    'EDITOR SNAPSHOT RETAINED': 'FTHRClips kept a copy of the editor state. Reopen the clip and check your edits before making further changes.',
    'TRASH EDITOR FOLLOW-UP': 'Check the library and Trash to see where the clip is before changing it again.',
    'CLIP RENAMED': 'The file has its new name. Refresh the library and check the clip and its upload history before making another change.',
    'WAIT FOR CLIP SAVE': 'Let the current clip finish saving, then start the manual recording again.',
    'WAIT FOR CAPTURE WORK': 'FTHRClips is finishing another clip. Wait for it to appear in the library, then start the manual recording.',
    'CLIP ALREADY PENDING': 'FTHRClips is already saving gameplay from the earlier request. Wait for that clip to appear in your library.',
    'RECORDING STOPPED — LOW DISK SPACE': 'FTHRClips stopped recording because the drive is nearly full. Check the recording folder, then free space or choose another drive before recording again.',
}

# These warnings also appear inside library, editor and settings dialogs.
_DIALOG_ACTIONS = (
    (('ALBUM NOT CREATED', 'ALBUM NOT DELETED', 'ALBUM NOT RENAMED', 'ALBUMS UNAVAILABLE',
      'SOME ALBUM CHANGES FAILED', 'SOME TAG CHANGES FAILED', 'TAGS UNCHANGED',
      'LIBRARY FLAGS UNCHANGED', 'CLIP DETAILS UNCHANGED', 'SOME CLIPS WERE NOT UPDATED'),
     'Reopen the library to check which changes were saved, then retry the remaining changes.'),
    (('SAVED SEARCH NOT CREATED', 'SAVED SEARCH NOT UPDATED', 'SAVED SEARCH NOT DELETED',
      'SAVED SEARCH NOT RENAMED'),
     'Reopen Saved Searches to check what was saved. Check the search name and filters, then try the change again.'),
    (('MOVE TO TRASH BLOCKED', 'DELETE BLOCKED', 'TRASH UNAVAILABLE', 'MOVE TO TRASH INCOMPLETE',
      'SOME CLIPS WERE KEPT', 'FILE CHANGE FAILED', 'CLIP IS BUSY', 'LIBRARY WORK IN PROGRESS'),
     'Wait for any save or export to finish. Check the library and Trash before retrying a change to a file.'),
    (('STORAGE LOCATION UNAVAILABLE', 'CLIPS FOLDER UNAVAILABLE', 'LIBRARY STORAGE'),
     'Check that the drive is connected and that you can save a file in the selected folder. Choose a different storage folder if needed.'),
    (('DIAGNOSTIC EXPORT FAILED', 'DIAGNOSTIC REPORT UNAVAILABLE'),
     'Try exporting the report again to a local folder with free space. If it still fails, include the error message when contacting support.'),
    (('COVER NOT SAVED', 'COVER SAVED'),
     'Reopen the clip to check its cover before choosing an image again.'),
    (('SHARE COULD NOT START', 'CLIP UNAVAILABLE'),
     'Open the original clip in your library and check that it plays, then try again.'),
    (('COULD NOT ADD AUDIO',), 'Check that the audio file opens in a media player, then select it again in the editor.'),
    (('COULD NOT CHANGE AUDIO CAPTURE',), 'Open Audio settings, check the selected device is available, and apply the change again.'),
    (('PRESET IS NOT VALID', 'COULD NOT CHANGE PERFORMANCE MODE'),
     'Open Settings, choose a supported option, and apply it again.'),
    (('SFTP PASSWORD', 'UPLOADER', 'UPLOAD EXTENSION'),
     'Open Upload Settings, check your selected service and sign-in details, then test the connection.'),
    (('LIBRARY BACKUP',), 'Check that the backup drive and destination folder are available and have free space. Keep the previous backup while you retry.'),
)
DIALOG_GUIDANCE = {title: action for titles, action in _DIALOG_ACTIONS for title in titles}


def error_guidance(title: str, *, cause: str = '', detail: str = '') -> str:
    """Use a specific diagnosis before falling back to the operation."""
    reason = detail.casefold()
    if title == 'CLIP SAVE FAILED' and 'capture engine is busy' in reason:
        return ('FTHRClips was busy and could not start saving. Let the current save finish, '
                'then press your save shortcut again. If it stays busy, restart capture.')
    if title == 'ENGINE COULD NOT START' and 'antivirus detection' in reason:
        return ('Windows security software blocked the recorder from starting. '
                'Check Protection History in Windows Security or your antivirus app. '
                'Send the detection name and FTHRClips version to support.')
    if cause == 'ENCODER_INIT_FAILED':
        return ('FTHRClips could not start video encoding on your graphics card. '
                'Open Settings → Performance, choose a supported encoder and restart capture. '
                'If it still fails, update your graphics driver and try again.')
    if title in {'CLIP SAVE FAILED', 'CLIP WAS NOT SAVED', 'EXPORT FAILED',
                 'MANUAL RECORDING FAILED', 'CLIP FINALIZATION FAILED'}:
        if any(term in reason for term in ('disk is full', 'disk full', 'not enough space', 'no space left')):
            return ('The drive ran out of space. Free space on the destination drive '
                    'or select a folder on another drive, then try again.')
    if title == 'CLIP NOT SAVED' and 'additional seconds' in reason:
        if 'exceeds' in reason:
            return detail
        if 'compatible capture engine' in reason:
            return ('FTHRClips could not include the seconds after your keypress. Update the app and recorder '
                    'together, or turn off additional seconds in Clip settings before saving again.')
        return ('Capture changed before FTHRClips finished including the seconds after your keypress. '
                'Once the new capture is ready, use your save shortcut again.')
    return ERROR_GUIDANCE.get(title, '')
