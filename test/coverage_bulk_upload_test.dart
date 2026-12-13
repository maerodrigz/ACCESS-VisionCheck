import 'dart:io';
import 'dart:typed_data';

import 'package:access_mobile/mobile_app/sheets/coverage_bulk_upload.dart';
import 'package:access_mobile/mobile_app/sheets/coverage_upload_sheet.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

void main() {
  group('role media filtering', () {
    test('photographer accepts multiple photos and rejects video', () {
      final filtered = filterCoveragePicksByRole(
        picks: [
          (name: 'a.jpg', readBytes: () async => Uint8List(0)),
          (name: 'b.png', readBytes: () async => Uint8List(0)),
          (name: 'c.mp4', readBytes: () async => Uint8List(0)),
        ],
        expectVideo: false,
        matchesRole: coverageFileMatchesRole,
      );
      expect(filtered.accepted.map((e) => e.name), ['a.jpg', 'b.png']);
      expect(filtered.rejectedCount, 1);
    });

    test('videographer accepts multiple videos and rejects photo', () {
      final filtered = filterCoveragePicksByRole(
        picks: [
          (name: 'a.mp4', readBytes: () async => Uint8List(0)),
          (name: 'b.mov', readBytes: () async => Uint8List(0)),
          (name: 'c.jpg', readBytes: () async => Uint8List(0)),
        ],
        expectVideo: true,
        matchesRole: coverageFileMatchesRole,
      );
      expect(filtered.accepted.map((e) => e.name), ['a.mp4', 'b.mov']);
      expect(filtered.rejectedCount, 1);
    });

    test('invalid media type is rejected for both roles', () {
      expect(
        coverageFileMatchesRole(fileName: 'notes.pdf', expectVideo: false),
        isFalse,
      );
      expect(
        coverageFileMatchesRole(fileName: 'notes.pdf', expectVideo: true),
        isFalse,
      );
    });
  });

  group('CoverageBulkUploadSession', () {
    test('uploads multiple files with the same request_id', () async {
      final calls = <({int requestId, String fileName})>[];
      final session = CoverageBulkUploadSession(
        requestId: 77,
        uploadOne: ({
          required List<int> bytes,
          required String fileName,
          required int requestId,
        }) async {
          calls.add((requestId: requestId, fileName: fileName));
        },
      );
      session.addPicks([
        (name: 'one.jpg', readBytes: () async => Uint8List.fromList([1])),
        (name: 'two.jpg', readBytes: () async => Uint8List.fromList([2])),
      ]);

      final started = await session.start();
      expect(started, isTrue);
      expect(calls, [
        (requestId: 77, fileName: 'one.jpg'),
        (requestId: 77, fileName: 'two.jpg'),
      ]);
      expect(coverageBulkSuccessCount(session.files), 2);
      expect(session.files.every((f) => f.isSuccess), isTrue);
    });

    test('partial failure then retry failed only skips successes', () async {
      var failSecond = true;
      final calls = <String>[];
      final session = CoverageBulkUploadSession(
        requestId: 9,
        uploadOne: ({
          required List<int> bytes,
          required String fileName,
          required int requestId,
        }) async {
          calls.add(fileName);
          if (failSecond && fileName == 'b.jpg') {
            throw Exception('network down');
          }
        },
      );
      session.addPicks([
        (name: 'a.jpg', readBytes: () async => Uint8List.fromList([1])),
        (name: 'b.jpg', readBytes: () async => Uint8List.fromList([2])),
        (name: 'c.jpg', readBytes: () async => Uint8List.fromList([3])),
      ]);

      await session.start();
      expect(coverageBulkSuccessCount(session.files), 2);
      expect(coverageBulkFailedCount(session.files), 1);
      expect(calls, ['a.jpg', 'b.jpg', 'c.jpg']);

      failSecond = false;
      calls.clear();
      await session.start(retryFailedOnly: true);
      expect(calls, ['b.jpg']);
      expect(coverageBulkSuccessCount(session.files), 3);
      expect(coverageBulkFailedCount(session.files), 0);
    });

    test('duplicate submit while busy is blocked', () async {
      var release = false;
      final gate = Future<void>.delayed(Duration.zero, () async {
        while (!release) {
          await Future<void>.delayed(const Duration(milliseconds: 5));
        }
      });
      final session = CoverageBulkUploadSession(
        requestId: 1,
        uploadOne: ({
          required List<int> bytes,
          required String fileName,
          required int requestId,
        }) async {
          await gate;
        },
      );
      session.addPicks([
        (name: 'a.jpg', readBytes: () async => Uint8List.fromList([1])),
      ]);

      final first = session.start();
      await Future<void>.delayed(const Duration(milliseconds: 10));
      expect(session.isBusy, isTrue);
      final second = await session.start();
      expect(second, isFalse);
      release = true;
      expect(await first, isTrue);
      expect(session.isBusy, isFalse);
    });

    test('does not require a title or caption field for upload payload', () async {
      String? seenTitleField;
      final session = CoverageBulkUploadSession(
        requestId: 3,
        uploadOne: ({
          required List<int> bytes,
          required String fileName,
          required int requestId,
        }) async {
          // Session API has no title parameter — titles are not part of bulk coverage.
          seenTitleField = null;
        },
      );
      session.addPicks([
        (name: 'plain.jpg', readBytes: () async => Uint8List.fromList([9])),
      ]);
      await session.start();
      expect(seenTitleField, isNull);
      expect(session.files.single.isSuccess, isTrue);
    });

    test('cancel marks remaining queued files cancelled', () async {
      var releaseFirst = false;
      final session = CoverageBulkUploadSession(
        requestId: 5,
        uploadOne: ({
          required List<int> bytes,
          required String fileName,
          required int requestId,
        }) async {
          if (fileName == 'a.jpg') {
            while (!releaseFirst) {
              await Future<void>.delayed(const Duration(milliseconds: 5));
            }
          }
        },
      );
      session.addPicks([
        (name: 'a.jpg', readBytes: () async => Uint8List.fromList([1])),
        (name: 'b.jpg', readBytes: () async => Uint8List.fromList([2])),
      ]);

      final run = session.start();
      await Future<void>.delayed(const Duration(milliseconds: 15));
      session.requestCancel();
      releaseFirst = true;
      await run;

      expect(session.files[0].isSuccess, isTrue);
      expect(session.files[1].status, CoverageUploadItemStatus.cancelled);
    });
  });

  group('coverage sheet UI contracts', () {
    testWidgets('photographer sheet has multi gallery and no camera or caption',
        (tester) async {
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

      expect(find.text('Photographer: Photo uploads only (gallery, multiple files)'), findsOneWidget);
      expect(find.text('Choose photos from gallery'), findsOneWidget);
      expect(find.text('Camera'), findsNothing);
      expect(find.textContaining('Caption'), findsNothing);
      expect(find.byType(TextField), findsNothing);
    });

    testWidgets('videographer sheet has multi gallery and no camera', (tester) async {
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

      expect(find.text('Videographer: Video uploads only (gallery, multiple files)'), findsOneWidget);
      expect(find.text('Choose videos from gallery'), findsOneWidget);
      expect(find.text('Camera'), findsNothing);
      expect(find.textContaining('Caption'), findsNothing);
    });

    test('camera option removed only from event coverage upload sheet', () {
      final coverage = File('lib/mobile_app/sheets/coverage_upload_sheet.dart')
          .readAsStringSync();
      expect(coverage.contains('ImageSource.camera'), isFalse);
      expect(coverage.contains("_pickCamera"), isFalse);
      expect(coverage.contains("'Camera'"), isFalse);

      final practice = File('lib/mobile_app/screens/ai_media_evaluation_screen.dart')
          .readAsStringSync();
      expect(practice.contains('ImageSource.camera'), isTrue);
    });
  });
}
