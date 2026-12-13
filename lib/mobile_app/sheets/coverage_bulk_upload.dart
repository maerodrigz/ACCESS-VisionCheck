import 'package:flutter/foundation.dart';

/// Per-file status for a member event-coverage bulk upload session.
enum CoverageUploadItemStatus {
  queued,
  uploading,
  success,
  failed,
  cancelled,
}

/// One selected file awaiting (or completing) upload via `POST /media/upload`.
class CoverageQueuedFile {
  CoverageQueuedFile({
    required this.id,
    required this.fileName,
    required this.readBytes,
    this.status = CoverageUploadItemStatus.queued,
    this.errorMessage,
  });

  final String id;
  final String fileName;
  final Future<Uint8List> Function() readBytes;
  CoverageUploadItemStatus status;
  String? errorMessage;

  bool get isSuccess => status == CoverageUploadItemStatus.success;
  bool get isFailed => status == CoverageUploadItemStatus.failed;
  bool get isQueued => status == CoverageUploadItemStatus.queued;
  bool get canRetry => status == CoverageUploadItemStatus.failed;
}

/// Result of filtering gallery picks by photographer/videographer role.
class CoveragePickFilterResult {
  const CoveragePickFilterResult({
    required this.accepted,
    required this.rejectedCount,
  });

  final List<({String name, Future<Uint8List> Function() readBytes})> accepted;
  final int rejectedCount;
}

/// Keeps files that match the assignment media type; drops the rest.
CoveragePickFilterResult filterCoveragePicksByRole({
  required List<({String name, Future<Uint8List> Function() readBytes})> picks,
  required bool expectVideo,
  required bool Function({required String fileName, required bool expectVideo})
      matchesRole,
}) {
  final accepted = <({String name, Future<Uint8List> Function() readBytes})>[];
  var rejected = 0;
  for (final pick in picks) {
    if (matchesRole(fileName: pick.name, expectVideo: expectVideo)) {
      accepted.add(pick);
    } else {
      rejected += 1;
    }
  }
  return CoveragePickFilterResult(accepted: accepted, rejectedCount: rejected);
}

/// Overall progress for UI (0.0–1.0). Terminal files count toward done.
double coverageBulkOverallProgress(List<CoverageQueuedFile> files) {
  if (files.isEmpty) return 0;
  final done = files
      .where(
        (f) =>
            f.status == CoverageUploadItemStatus.success ||
            f.status == CoverageUploadItemStatus.failed ||
            f.status == CoverageUploadItemStatus.cancelled,
      )
      .length;
  return done / files.length;
}

int coverageBulkSuccessCount(List<CoverageQueuedFile> files) =>
    files.where((f) => f.isSuccess).length;

int coverageBulkFailedCount(List<CoverageQueuedFile> files) =>
    files.where((f) => f.isFailed).length;

List<CoverageQueuedFile> coverageBulkRetryTargets(List<CoverageQueuedFile> files) =>
    files.where((f) => f.canRetry).toList(growable: false);

/// Serialized multi-file upload against the existing single-file endpoint.
///
/// Successful files are never re-uploaded on retry. Cancel stops the queue after
/// the in-flight file finishes (or before bytes are sent if cancel lands earlier).
class CoverageBulkUploadSession {
  CoverageBulkUploadSession({
    required this.requestId,
    required Future<void> Function({
      required List<int> bytes,
      required String fileName,
      required int requestId,
    }) uploadOne,
    void Function()? onChanged,
  })  : _uploadOne = uploadOne,
        _onChanged = onChanged;

  final int requestId;
  final Future<void> Function({
    required List<int> bytes,
    required String fileName,
    required int requestId,
  }) _uploadOne;
  final void Function()? _onChanged;

  final List<CoverageQueuedFile> files = [];
  bool _busy = false;
  bool _cancelRequested = false;
  int _idSeq = 0;

  bool get isBusy => _busy;
  bool get cancelRequested => _cancelRequested;

  void _notify() => _onChanged?.call();

  String _nextId() {
    _idSeq += 1;
    return 'cov-$_idSeq';
  }

  /// Append accepted picks (does not start upload).
  void addPicks(
    List<({String name, Future<Uint8List> Function() readBytes})> picks,
  ) {
    for (final pick in picks) {
      files.add(
        CoverageQueuedFile(
          id: _nextId(),
          fileName: pick.name,
          readBytes: pick.readBytes,
        ),
      );
    }
    _notify();
  }

  void removeQueued(String id) {
    if (_busy) return;
    files.removeWhere(
      (f) => f.id == id && f.status == CoverageUploadItemStatus.queued,
    );
    _notify();
  }

  /// Start uploading. Returns false when a duplicate submit was blocked.
  ///
  /// When [retryFailedOnly] is true, only previously failed files are reset and
  /// uploaded; successful files are left untouched.
  Future<bool> start({bool retryFailedOnly = false}) async {
    if (_busy) return false;
    _busy = true;
    _cancelRequested = false;

    final Set<String> allowIds;
    if (retryFailedOnly) {
      allowIds = {
        for (final f in files)
          if (f.canRetry) f.id,
      };
      for (final f in files) {
        if (allowIds.contains(f.id)) {
          f.status = CoverageUploadItemStatus.queued;
          f.errorMessage = null;
        }
      }
    } else {
      allowIds = {
        for (final f in files)
          if (f.status == CoverageUploadItemStatus.queued) f.id,
      };
    }
    _notify();

    try {
      for (final file in List<CoverageQueuedFile>.from(files)) {
        if (_cancelRequested) {
          if (file.status == CoverageUploadItemStatus.queued &&
              allowIds.contains(file.id)) {
            file.status = CoverageUploadItemStatus.cancelled;
          }
          continue;
        }
        if (!allowIds.contains(file.id)) continue;
        if (file.status != CoverageUploadItemStatus.queued) continue;

        file.status = CoverageUploadItemStatus.uploading;
        file.errorMessage = null;
        _notify();

        try {
          final bytes = await file.readBytes();
          if (_cancelRequested) {
            file.status = CoverageUploadItemStatus.cancelled;
            _notify();
            continue;
          }
          await _uploadOne(
            bytes: bytes,
            fileName: file.fileName,
            requestId: requestId,
          );
          file.status = CoverageUploadItemStatus.success;
          file.errorMessage = null;
        } catch (e) {
          file.status = CoverageUploadItemStatus.failed;
          file.errorMessage =
              e.toString().replaceFirst('ApiException: ', '').trim();
        }
        _notify();
      }

      if (_cancelRequested) {
        for (final file in files) {
          if (file.status == CoverageUploadItemStatus.queued &&
              allowIds.contains(file.id)) {
            file.status = CoverageUploadItemStatus.cancelled;
          }
        }
        _notify();
      }
    } finally {
      _busy = false;
      _notify();
    }
    return true;
  }

  void requestCancel() {
    if (!_busy) return;
    _cancelRequested = true;
    _notify();
  }
}
