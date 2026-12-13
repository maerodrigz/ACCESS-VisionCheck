import 'package:flutter/material.dart';
import 'package:image_picker/image_picker.dart';
import 'package:access_mobile/shared/themes/theme.dart';
import 'package:access_mobile/shared/controllers/member_data_controller.dart';
import 'package:access_mobile/shared/controllers/app_state.dart';
import 'package:access_mobile/shared/legal/access_legal_content.dart';
import 'package:access_mobile/shared/screens/legal_document_screen.dart';
import 'package:access_mobile/mobile_app/widgets/mobile_ui_kit.dart';
import 'package:access_mobile/mobile_app/widgets/member_dashboard_theme.dart';
import 'package:access_mobile/mobile_app/widgets/member_rankings_xp_config.dart';
import 'package:access_mobile/mobile_app/sheets/coverage_bulk_upload.dart';

/// Whether the assignment role may upload photos (`false`) or videos (`true`).
/// Returns null when the role is unknown / not upload-capable.
bool? coverageUploadIsVideoForRole(String? taskRole) {
  final r = (taskRole ?? '').trim().toLowerCase();
  if (r.contains('video')) return true;
  if (r.contains('photo')) return false;
  return null;
}

/// True when the linked Documentation Request was marked Completed by Admin.
/// Uses authoritative `request_status` from `GET /tasks` — not event date or upload count.
bool documentationRequestIsCompleted(Challenge task) {
  final s = (task.requestStatus ?? '').trim().toLowerCase();
  return s == 'completed';
}

/// True when the member may open the coverage upload sheet for this assignment.
bool memberCanUploadCoverage(Challenge task) {
  if (task.requestId == null) return false;
  if (documentationRequestIsCompleted(task)) return false;
  final roleOk = coverageUploadIsVideoForRole(task.taskRole);
  if (roleOk == null) return false;
  final s = task.status.toLowerCase();
  if (s == 'declined' || s == 'cancelled' || s == 'canceled') return false;
  if (s == 'pending_acceptance' || s == 'assigned') return false;
  return s == 'accepted' || s == 'in_progress';
}

bool memberCanUploadCoverageForEvent(CalendarEvent event) {
  if (event.requestId == null) return false;
  if (!memberIsAssignedToEvent(event)) return false;
  final assignment = memberAssignmentForEvent(event);
  if (assignment != null) return memberCanUploadCoverage(assignment);
  return false;
}

@visibleForTesting
class CoverageUploadLaunchArgs {
  const CoverageUploadLaunchArgs({
    required this.requestId,
    required this.eventTitle,
    required this.taskRole,
    required this.isVideoOnly,
  });

  final int requestId;
  final String eventTitle;
  final String taskRole;
  final bool isVideoOnly;
}

/// Builds launch args when upload is allowed; otherwise null.
@visibleForTesting
CoverageUploadLaunchArgs? coverageUploadLaunchArgsForTask(Challenge task) {
  if (!memberCanUploadCoverage(task)) return null;
  final requestId = task.requestId;
  if (requestId == null) return null;
  final isVideo = coverageUploadIsVideoForRole(task.taskRole);
  if (isVideo == null) return null;
  return CoverageUploadLaunchArgs(
    requestId: requestId,
    eventTitle: task.title,
    taskRole: task.taskRole ?? '',
    isVideoOnly: isVideo,
  );
}

const _photoExtensions = {
  '.jpg',
  '.jpeg',
  '.png',
  '.gif',
  '.webp',
};

const _videoExtensions = {
  '.mp4',
  '.mov',
  '.avi',
  '.webm',
  '.mkv',
  '.m4v',
  '.3gp',
};

@visibleForTesting
bool coverageFileMatchesRole({
  required String fileName,
  required bool expectVideo,
}) {
  final lower = fileName.trim().toLowerCase();
  final dot = lower.lastIndexOf('.');
  if (dot < 0) return false;
  final ext = lower.substring(dot);
  if (expectVideo) return _videoExtensions.contains(ext);
  return _photoExtensions.contains(ext);
}

/// Opens the event coverage upload sheet for an assigned documentation request.
Future<void> showCoverageUploadSheet(
  BuildContext context, {
  required int requestId,
  required String eventTitle,
  required String taskRole,
}) {
  final isVideo = coverageUploadIsVideoForRole(taskRole);
  if (isVideo == null) {
    ScaffoldMessenger.of(context).showSnackBar(
      const SnackBar(
        content: Text('Only photographer or videographer assignments can upload.'),
        backgroundColor: kRed,
      ),
    );
    return Future.value();
  }
  return showModalBottomSheet<void>(
    context: context,
    isScrollControlled: true,
    backgroundColor: kSurface,
    shape: const RoundedRectangleBorder(
      borderRadius: BorderRadius.vertical(top: Radius.circular(20)),
    ),
    builder: (ctx) => _CoverageUploadSheet(
      requestId: requestId,
      eventTitle: eventTitle,
      taskRole: taskRole,
      lockedIsVideo: isVideo,
    ),
  );
}

class _CoverageUploadSheet extends StatefulWidget {
  const _CoverageUploadSheet({
    required this.requestId,
    required this.eventTitle,
    required this.taskRole,
    required this.lockedIsVideo,
  });

  final int requestId;
  final String eventTitle;
  final String taskRole;
  final bool lockedIsVideo;

  @override
  State<_CoverageUploadSheet> createState() => _CoverageUploadSheetState();
}

class _CoverageUploadSheetState extends State<_CoverageUploadSheet> {
  final _picker = ImagePicker();

  late final bool _isVideo = widget.lockedIsVideo;
  late final CoverageBulkUploadSession _session = CoverageBulkUploadSession(
    requestId: widget.requestId,
    uploadOne: ({
      required List<int> bytes,
      required String fileName,
      required int requestId,
    }) {
      return memberDataController.uploadEventCoverage(
        bytes: bytes,
        fileName: fileName,
        requestId: requestId,
        refreshAfter: false,
      );
    },
    onChanged: () {
      if (mounted) setState(() {});
    },
  );

  bool _standardsAccepted = false;
  bool _picking = false;

  String get _roleLabel {
    final r = widget.taskRole.toLowerCase();
    if (r.contains('video')) return 'Videographer';
    if (r.contains('photo')) return 'Photographer';
    return formatTaskRole(widget.taskRole);
  }

  Future<void> _pickGallery() async {
    if (_session.isBusy || _picking) return;
    setState(() => _picking = true);
    try {
      final List<XFile> picked;
      if (_isVideo) {
        // Gallery multi-select (may include photos); role filter drops non-videos.
        picked = await _picker.pickMultipleMedia();
      } else {
        picked = await _picker.pickMultiImage(imageQuality: 90);
      }
      if (!mounted || picked.isEmpty) return;

      final raw = picked
          .map(
            (x) => (
              name: x.name,
              readBytes: () => x.readAsBytes(),
            ),
          )
          .toList(growable: false);

      final filtered = filterCoveragePicksByRole(
        picks: raw,
        expectVideo: _isVideo,
        matchesRole: coverageFileMatchesRole,
      );
      if (filtered.rejectedCount > 0) {
        _toast(
          _isVideo
              ? 'Skipped ${filtered.rejectedCount} non-video file(s). Videographers may upload videos only.'
              : 'Skipped ${filtered.rejectedCount} non-photo file(s). Photographers may upload photos only.',
          success: false,
        );
      }
      if (filtered.accepted.isEmpty) return;
      _session.addPicks(filtered.accepted);
    } finally {
      if (mounted) setState(() => _picking = false);
    }
  }

  Future<void> _submit({required bool retryFailedOnly}) async {
    if (_session.isBusy) return;
    if (!_standardsAccepted) {
      _toast('Please confirm these uploads meet ACCESS content standards.', success: false);
      return;
    }

    final hasWork = retryFailedOnly
        ? coverageBulkFailedCount(_session.files) > 0
        : _session.files.any((f) => f.isQueued);
    if (!hasWork) {
      _toast(
        retryFailedOnly
            ? 'No failed uploads to retry.'
            : (_isVideo ? 'Choose videos first.' : 'Choose photos first.'),
        success: false,
      );
      return;
    }

    final started = await _session.start(retryFailedOnly: retryFailedOnly);
    if (!started) return;

    try {
      await memberDataController.refreshAfterCoverageUploads();
    } catch (_) {}

    if (!mounted) return;
    final ok = coverageBulkSuccessCount(_session.files);
    final fail = coverageBulkFailedCount(_session.files);
    if (fail == 0 && ok > 0) {
      Navigator.pop(context);
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(
          content: Text(
            ok == 1
                ? 'Coverage uploaded for ${widget.eventTitle}'
                : '$ok files uploaded for ${widget.eventTitle}',
          ),
          backgroundColor: kGreen,
        ),
      );
    } else if (fail > 0) {
      _toast(
        '$ok uploaded, $fail failed. Retry failed files only.',
        success: false,
      );
    }
  }

  void _toast(String message, {required bool success}) {
    ScaffoldMessenger.of(context).showSnackBar(
      SnackBar(
        content: Text(message),
        backgroundColor: success ? kGreen : kRed,
      ),
    );
  }

  String _statusLabel(CoverageQueuedFile file) {
    switch (file.status) {
      case CoverageUploadItemStatus.queued:
        return 'Queued';
      case CoverageUploadItemStatus.uploading:
        return 'Uploading…';
      case CoverageUploadItemStatus.success:
        return 'Uploaded';
      case CoverageUploadItemStatus.failed:
        return file.errorMessage?.isNotEmpty == true
            ? 'Failed: ${file.errorMessage}'
            : 'Failed';
      case CoverageUploadItemStatus.cancelled:
        return 'Cancelled';
    }
  }

  Color _statusColor(CoverageUploadItemStatus status) {
    switch (status) {
      case CoverageUploadItemStatus.success:
        return kGreen;
      case CoverageUploadItemStatus.failed:
        return kRed;
      case CoverageUploadItemStatus.uploading:
        return kAccent;
      case CoverageUploadItemStatus.cancelled:
        return kTextSecondary;
      case CoverageUploadItemStatus.queued:
        return kTextSecondary;
    }
  }

  @override
  Widget build(BuildContext context) {
    final bottom = MediaQuery.viewInsetsOf(context).bottom;
    final mediaLabel = _isVideo ? 'Video' : 'Photo';
    final files = _session.files;
    final busy = _session.isBusy;
    final progress = coverageBulkOverallProgress(files);
    final successCount = coverageBulkSuccessCount(files);
    final failedCount = coverageBulkFailedCount(files);
    final queuedCount = files.where((f) => f.isQueued).length;

    return Padding(
      padding: EdgeInsets.fromLTRB(20, 12, 20, 20 + bottom),
      child: SingleChildScrollView(
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          mainAxisSize: MainAxisSize.min,
          children: [
            Center(
              child: Container(
                width: 40,
                height: 4,
                decoration: BoxDecoration(
                  color: kBorder,
                  borderRadius: BorderRadius.circular(2),
                ),
              ),
            ),
            const SizedBox(height: 16),
            Text(
              'Upload event coverage',
              style: memberDashboardSectionTitleStyle.copyWith(fontSize: 18),
            ),
            const SizedBox(height: 4),
            Text(
              widget.eventTitle,
              style: memberDashboardMetaStyle.copyWith(
                color: kAccent,
                fontWeight: FontWeight.w600,
              ),
            ),
            const SizedBox(height: 6),
            Text(
              '$_roleLabel: $mediaLabel uploads only (gallery, multiple files)',
              style: memberDashboardBodyStyle.copyWith(fontSize: 12),
            ),
            const SizedBox(height: 16),
            Container(
              padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 10),
              decoration: BoxDecoration(
                color: kSurfaceAlt,
                borderRadius: BorderRadius.circular(12),
                border: Border.all(color: kBorder),
              ),
              child: Row(
                children: [
                  Icon(
                    _isVideo ? Icons.videocam_outlined : Icons.photo_outlined,
                    color: kAccent,
                    size: 20,
                  ),
                  const SizedBox(width: 10),
                  Text(
                    mediaLabel,
                    style: memberDashboardBodyStyle.copyWith(
                      fontWeight: FontWeight.w700,
                      color: kTextPrimary,
                    ),
                  ),
                ],
              ),
            ),
            const SizedBox(height: 16),
            OutlinedButton.icon(
              onPressed: busy || _picking ? null : _pickGallery,
              icon: Icon(
                _isVideo ? Icons.video_library_outlined : Icons.photo_library_outlined,
                size: 18,
              ),
              label: Text(
                _isVideo ? 'Choose videos from gallery' : 'Choose photos from gallery',
              ),
              style: OutlinedButton.styleFrom(
                foregroundColor: kAccent,
                padding: const EdgeInsets.symmetric(vertical: 12),
              ),
            ),
            if (files.isNotEmpty) ...[
              const SizedBox(height: 14),
              Text(
                '${files.length} selected · $successCount uploaded · $failedCount failed',
                style: memberDashboardMetaStyle,
              ),
              const SizedBox(height: 8),
              ClipRRect(
                borderRadius: BorderRadius.circular(6),
                child: LinearProgressIndicator(
                  value: busy || successCount + failedCount > 0 ? progress : 0,
                  minHeight: 6,
                  backgroundColor: kBorder,
                  color: failedCount > 0 && !busy ? kRed : kAccent,
                ),
              ),
              const SizedBox(height: 10),
              ...files.map((file) {
                return Padding(
                  padding: const EdgeInsets.only(bottom: 8),
                  child: Container(
                    padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 8),
                    decoration: BoxDecoration(
                      color: kSurfaceAlt,
                      borderRadius: BorderRadius.circular(10),
                      border: Border.all(color: kBorder),
                    ),
                    child: Row(
                      children: [
                        Icon(
                          _isVideo ? Icons.videocam_rounded : Icons.image_rounded,
                          color: _statusColor(file.status),
                          size: 20,
                        ),
                        const SizedBox(width: 8),
                        Expanded(
                          child: Column(
                            crossAxisAlignment: CrossAxisAlignment.start,
                            children: [
                              Text(
                                file.fileName,
                                maxLines: 1,
                                overflow: TextOverflow.ellipsis,
                                style: memberDashboardBodyStyle.copyWith(fontSize: 12),
                              ),
                              Text(
                                _statusLabel(file),
                                maxLines: 2,
                                overflow: TextOverflow.ellipsis,
                                style: memberDashboardMetaStyle.copyWith(
                                  color: _statusColor(file.status),
                                  fontSize: 11,
                                ),
                              ),
                            ],
                          ),
                        ),
                        if (file.status == CoverageUploadItemStatus.uploading)
                          const SizedBox(
                            width: 18,
                            height: 18,
                            child: CircularProgressIndicator(strokeWidth: 2),
                          )
                        else if (!busy && file.isQueued)
                          IconButton(
                            onPressed: () => _session.removeQueued(file.id),
                            icon: const Icon(Icons.close_rounded, size: 18),
                            color: kTextSecondary,
                            visualDensity: VisualDensity.compact,
                          ),
                      ],
                    ),
                  ),
                );
              }),
            ],
            const SizedBox(height: 8),
            CheckboxListTile(
              value: _standardsAccepted,
              onChanged: busy
                  ? null
                  : (v) => setState(() => _standardsAccepted = v ?? false),
              controlAffinity: ListTileControlAffinity.leading,
              contentPadding: EdgeInsets.zero,
              activeColor: kAccent,
              title: Text(
                'I confirm these files meet ACCESS content standards and are appropriate event coverage.',
                style: memberDashboardBodyStyle.copyWith(fontSize: 12, height: 1.35),
              ),
              subtitle: TextButton(
                onPressed: () => openAccessLegalDocument(
                  context,
                  AccessLegalDocument.contentStandards,
                ),
                style: TextButton.styleFrom(
                  padding: EdgeInsets.zero,
                  minimumSize: Size.zero,
                  tapTargetSize: MaterialTapTargetSize.shrinkWrap,
                ),
                child: Text(
                  MemberXpConfig.contentStandardsTitle,
                  style: memberDashboardMetaStyle.copyWith(
                    color: kAccent,
                    fontWeight: FontWeight.w600,
                  ),
                ),
              ),
            ),
            const SizedBox(height: 8),
            if (busy)
              OutlinedButton(
                onPressed: () => _session.requestCancel(),
                style: OutlinedButton.styleFrom(
                  foregroundColor: kRed,
                  minimumSize: const Size.fromHeight(kMobileMinTouch),
                  shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(12)),
                ),
                child: Text(
                  _session.cancelRequested ? 'Cancelling…' : 'Cancel remaining',
                  style: const TextStyle(fontWeight: FontWeight.w700),
                ),
              )
            else ...[
              FilledButton(
                onPressed: queuedCount == 0
                    ? null
                    : () => _submit(retryFailedOnly: false),
                style: FilledButton.styleFrom(
                  backgroundColor: kMemberButtonPrimary,
                  minimumSize: const Size.fromHeight(kMobileMinTouch),
                  shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(12)),
                ),
                child: Text(
                  queuedCount <= 1 ? 'Upload coverage' : 'Upload $queuedCount files',
                  style: const TextStyle(fontWeight: FontWeight.w700),
                ),
              ),
              if (failedCount > 0) ...[
                const SizedBox(height: 8),
                OutlinedButton(
                  onPressed: () => _submit(retryFailedOnly: true),
                  style: OutlinedButton.styleFrom(
                    foregroundColor: kAccent,
                    minimumSize: const Size.fromHeight(kMobileMinTouch),
                    shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(12)),
                  ),
                  child: Text(
                    'Retry $failedCount failed',
                    style: const TextStyle(fontWeight: FontWeight.w700),
                  ),
                ),
              ],
            ],
          ],
        ),
      ),
    );
  }
}
