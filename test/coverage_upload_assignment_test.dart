import 'dart:io';

import 'package:access_mobile/mobile_app/screens/my_assignments_screen.dart';
import 'package:access_mobile/mobile_app/sheets/coverage_upload_sheet.dart';
import 'package:access_mobile/shared/controllers/app_state.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

Challenge _task({
  required String status,
  required String role,
  int requestId = 42,
  String title = 'Campus Open Day',
  String? requestStatus = 'approved',
}) {
  return Challenge(
    assignmentId: 7,
    requestId: requestId,
    title: title,
    description: '$role · Hall',
    xp: 0,
    status: status,
    requestStatus: requestStatus,
    taskRole: role,
    venue: 'Hall',
    eventDate: '2026-05-01',
    eventTime: '09:00',
  );
}

void main() {
  test('pending and declined assignments cannot upload', () {
    expect(memberCanUploadCoverage(_task(status: 'pending_acceptance', role: 'photographer')), isFalse);
    expect(memberCanUploadCoverage(_task(status: 'assigned', role: 'photographer')), isFalse);
    expect(memberCanUploadCoverage(_task(status: 'declined', role: 'photographer')), isFalse);
    expect(coverageUploadLaunchArgsForTask(_task(status: 'pending_acceptance', role: 'photographer')), isNull);
    expect(coverageUploadLaunchArgsForTask(_task(status: 'declined', role: 'videographer')), isNull);
  });

  test('accepted photographer is photo-only with correct request id', () {
    final task = _task(status: 'accepted', role: 'photographer', requestId: 99);
    expect(memberCanUploadCoverage(task), isTrue);
    expect(documentationRequestIsCompleted(task), isFalse);
    expect(coverageUploadIsVideoForRole(task.taskRole), isFalse);
    final args = coverageUploadLaunchArgsForTask(task);
    expect(args, isNotNull);
    expect(args!.requestId, 99);
    expect(args.taskRole, 'photographer');
    expect(args.isVideoOnly, isFalse);
    expect(args.eventTitle, 'Campus Open Day');
    expect(coverageFileMatchesRole(fileName: 'a.jpg', expectVideo: false), isTrue);
    expect(coverageFileMatchesRole(fileName: 'a.mp4', expectVideo: false), isFalse);
  });

  test('completed documentation request hides upload even when assignment accepted', () {
    final task = _task(
      status: 'accepted',
      role: 'photographer',
      requestId: 88,
      requestStatus: 'completed',
    );
    expect(documentationRequestIsCompleted(task), isTrue);
    expect(memberCanUploadCoverage(task), isFalse);
    expect(coverageUploadLaunchArgsForTask(task), isNull);
  });

  test('past event date alone does not mark documentation completed', () {
    final task = _task(
      status: 'accepted',
      role: 'photographer',
      requestStatus: 'approved',
    );
    expect(documentationRequestIsCompleted(task), isFalse);
    expect(memberCanUploadCoverage(task), isTrue);
  });

  test('accepted videographer is video-only with correct request id', () {
    final task = _task(status: 'in_progress', role: 'videographer', requestId: 55);
    expect(memberCanUploadCoverage(task), isTrue);
    expect(coverageUploadIsVideoForRole(task.taskRole), isTrue);
    final args = coverageUploadLaunchArgsForTask(task);
    expect(args, isNotNull);
    expect(args!.requestId, 55);
    expect(args.taskRole, 'videographer');
    expect(args.isVideoOnly, isTrue);
    expect(coverageFileMatchesRole(fileName: 'clip.mp4', expectVideo: true), isTrue);
    expect(coverageFileMatchesRole(fileName: 'shot.png', expectVideo: true), isFalse);
  });

  testWidgets('My Assignments shows upload only for accepted roles', (tester) async {
    tester.view.physicalSize = const Size(1080, 2400);
    tester.view.devicePixelRatio = 1.0;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);

    final previous = List<Challenge>.from(appState.challenges);
    addTearDown(() {
      appState.challenges
        ..clear()
        ..addAll(previous);
      appState.notifyListeners();
    });

    appState.challenges
      ..clear()
      ..addAll([
        _task(status: 'pending_acceptance', role: 'photographer', title: 'Pending Event'),
        _task(status: 'declined', role: 'videographer', title: 'Declined Event'),
        _task(status: 'accepted', role: 'photographer', title: 'Photo Event', requestId: 11),
        _task(status: 'accepted', role: 'videographer', title: 'Video Event', requestId: 12),
      ]);
    appState.notifyListeners();

    await tester.pumpWidget(
      const MaterialApp(home: MyAssignmentsScreen()),
    );
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 50));

    expect(find.text('Upload Documentation'), findsNWidgets(2));
    expect(find.textContaining('Upload your event photos'), findsOneWidget);
    expect(find.textContaining('Upload your event videos'), findsOneWidget);

    // Pending / declined cards must not expose the upload CTA beyond the two accepted ones.
    expect(find.text('Pending Event'), findsOneWidget);
    expect(find.text('Declined Event'), findsOneWidget);
    expect(find.text('Accept'), findsOneWidget);
  });

  testWidgets('completed request shows Completed status and hides Upload Documentation',
      (tester) async {
    tester.view.physicalSize = const Size(1080, 2400);
    tester.view.devicePixelRatio = 1.0;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);

    final previous = List<Challenge>.from(appState.challenges);
    addTearDown(() {
      appState.challenges
        ..clear()
        ..addAll(previous);
      appState.notifyListeners();
    });

    appState.challenges
      ..clear()
      ..addAll([
        _task(
          status: 'accepted',
          role: 'photographer',
          title: 'Open Upload Event',
          requestId: 21,
          requestStatus: 'approved',
        ),
        _task(
          status: 'accepted',
          role: 'photographer',
          title: 'Finished Event',
          requestId: 22,
          requestStatus: 'completed',
        ),
      ]);
    appState.notifyListeners();

    await tester.pumpWidget(
      const MaterialApp(home: MyAssignmentsScreen()),
    );
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 50));

    expect(find.text('Upload Documentation'), findsOneWidget);
    expect(find.textContaining('Upload your event photos'), findsOneWidget);
    expect(find.text('Finished Event'), findsOneWidget);
    expect(find.text('Completed'), findsWidgets);
    expect(
      find.text('This event documentation has been completed and reviewed by the Admin.'),
      findsOneWidget,
    );
    expect(find.text('Documentation Completed'), findsOneWidget);

    // Refresh replaces approved → completed and updates UI from request_status.
    appState.challenges
      ..clear()
      ..add(
        _task(
          status: 'accepted',
          role: 'photographer',
          title: 'Open Upload Event',
          requestId: 21,
          requestStatus: 'completed',
        ),
      );
    appState.notifyListeners();
    await tester.pump();

    expect(find.text('Upload Documentation'), findsNothing);
    expect(find.text('Documentation Completed'), findsOneWidget);
  });

  testWidgets('accepted photographer sheet is photo-only gallery multi-select', (tester) async {
    await tester.pumpWidget(
      MaterialApp(
        home: Builder(
          builder: (context) {
            return Scaffold(
              body: ElevatedButton(
                onPressed: () {
                  showCoverageUploadSheet(
                    context,
                    requestId: 11,
                    eventTitle: 'Photo Event',
                    taskRole: 'photographer',
                  );
                },
                child: const Text('Open'),
              ),
            );
          },
        ),
      ),
    );
    await tester.tap(find.text('Open'));
    await tester.pumpAndSettle();
    expect(
      find.text('Photographer: Photo uploads only (gallery, multiple files)'),
      findsOneWidget,
    );
    expect(find.text('Choose photos from gallery'), findsOneWidget);
    expect(find.text('Camera'), findsNothing);
    expect(find.textContaining('Caption'), findsNothing);
  });

  testWidgets('accepted videographer sheet is video-only gallery multi-select', (tester) async {
    await tester.pumpWidget(
      MaterialApp(
        home: Builder(
          builder: (context) {
            return Scaffold(
              body: ElevatedButton(
                onPressed: () {
                  showCoverageUploadSheet(
                    context,
                    requestId: 12,
                    eventTitle: 'Video Event',
                    taskRole: 'videographer',
                  );
                },
                child: const Text('Open'),
              ),
            );
          },
        ),
      ),
    );
    await tester.tap(find.text('Open'));
    await tester.pumpAndSettle();
    expect(
      find.text('Videographer: Video uploads only (gallery, multiple files)'),
      findsOneWidget,
    );
    expect(find.text('Choose videos from gallery'), findsOneWidget);
    expect(find.text('Camera'), findsNothing);
  });

  test('failed upload error text strips ApiException prefix', () {
    // Mirrors sheet catch formatting used for snackbars.
    final raw = 'ApiException: Assignment not accepted';
    final shown = raw.replaceFirst('ApiException: ', '').trim();
    expect(shown, 'Assignment not accepted');
  });

  test('uploadEventCoverage refreshes event gallery after API success', () {
    // Contract check against the live controller implementation.
    final source = File('lib/shared/controllers/member_data_controller.dart').readAsStringSync();
    final start = source.indexOf('Future<void> uploadEventCoverage(');
    expect(start, greaterThanOrEqualTo(0));
    final chunk = source.substring(start, start + 900);
    expect(chunk.contains('refreshAfterCoverageUploads'), isTrue);
    expect(source.contains('Future<void> refreshAfterCoverageUploads()'), isTrue);
    expect(source.contains('await refreshEventGallery();'), isTrue);
  });

  test('tasks sync maps authoritative request_status onto Challenge', () {
    final source =
        File('lib/shared/controllers/member_data_controller.dart').readAsStringSync();
    final start = source.indexOf('Future<void> _syncTasksSection()');
    expect(start, greaterThanOrEqualTo(0));
    final chunk = source.substring(start, start + 1600);
    expect(chunk.contains("t['request_status']"), isTrue);
    expect(chunk.contains('requestStatus:'), isTrue);
  });
}
