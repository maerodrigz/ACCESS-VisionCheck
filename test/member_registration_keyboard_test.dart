import 'package:access_mobile/shared/screens/member_registration_screen.dart';
import 'package:access_mobile/shared/widgets/mobile_auth/mobile_auth_header.dart';
import 'package:access_mobile/shared/widgets/mobile_auth/mobile_auth_scaffold.dart';
import 'package:access_mobile/shared/widgets/registration_form_widgets.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

void main() {
  testWidgets('member registration scrolls and keeps Create Account reachable with keyboard inset',
      (tester) async {
    tester.view.physicalSize = const Size(390, 844);
    tester.view.devicePixelRatio = 1.0;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);

    await tester.pumpWidget(
      MediaQuery(
        data: const MediaQueryData(
          size: Size(390, 844),
          viewInsets: EdgeInsets.only(bottom: 320),
          padding: EdgeInsets.only(top: 24, bottom: 16),
        ),
        child: const MaterialApp(home: MemberRegistrationScreen()),
      ),
    );
    await tester.pumpAndSettle();

    expect(find.byType(MobileAuthScaffold), findsOneWidget);
    expect(find.byType(SingleChildScrollView), findsWidgets);

    // Focus password — field + visibility toggle must remain findable.
    final passwordField = find.widgetWithText(TextFormField, 'At least 6 characters');
    expect(passwordField, findsOneWidget);
    await tester.ensureVisible(passwordField);
    await tester.tap(passwordField);
    await tester.pumpAndSettle();
    expect(find.byIcon(Icons.visibility_outlined), findsWidgets);

    // Confirm password remains reachable above keyboard inset.
    final confirmField = find.widgetWithText(TextFormField, 'Re-enter password');
    await tester.ensureVisible(confirmField);
    await tester.tap(confirmField);
    await tester.pumpAndSettle();
    expect(confirmField, findsOneWidget);

    // User can scroll further to legal + Create Account.
    await tester.ensureVisible(find.text('Create Account'));
    expect(find.text('Create Account'), findsOneWidget);
    expect(find.textContaining('Terms'), findsWidgets);
  });

  testWidgets('password visibility toggle still works', (tester) async {
    tester.view.physicalSize = const Size(390, 844);
    tester.view.devicePixelRatio = 1.0;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);

    await tester.pumpWidget(const MaterialApp(home: MemberRegistrationScreen()));
    await tester.pumpAndSettle();

    final eye = find.byIcon(Icons.visibility_outlined).first;
    await tester.ensureVisible(eye);
    await tester.tap(eye);
    await tester.pump();
    expect(find.byIcon(Icons.visibility_off_outlined), findsWidgets);
  });

  testWidgets('registration validation still requires matching passwords', (tester) async {
    tester.view.physicalSize = const Size(390, 900);
    tester.view.devicePixelRatio = 1.0;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);

    await tester.pumpWidget(const MaterialApp(home: MemberRegistrationScreen()));
    await tester.pumpAndSettle();

    await tester.enterText(find.widgetWithText(TextFormField, 'Juan Dela Cruz'), 'Test User');
    await tester.enterText(find.widgetWithText(TextFormField, '2024-00001'), '2024-00001');
    await tester.enterText(
      find.widgetWithText(TextFormField, 'you@student.ustp.edu.ph'),
      'test@student.ustp.edu.ph',
    );
    await tester.enterText(find.widgetWithText(TextFormField, '09XX XXX XXXX'), '09171234567');
    await tester.enterText(
      find.widgetWithText(TextFormField, 'At least 6 characters'),
      'secret1',
    );
    await tester.enterText(find.widgetWithText(TextFormField, 'Re-enter password'), 'secret2');

    // Accept legal so Create Account is enabled.
    final checkbox = find.byType(Checkbox);
    expect(checkbox, findsOneWidget);
    await tester.ensureVisible(checkbox);
    await tester.tap(checkbox);
    await tester.pump();

    await tester.ensureVisible(find.text('Create Account'));
    await tester.tap(find.text('Create Account'));
    await tester.pump();

    expect(find.textContaining('match'), findsOneWidget);
  });

  test('mobile auth field scroll padding does not shove fields into the header', () {
    final pad = RegistrationFormField.mobileAuthFieldScrollPadding;
    expect(pad.top, greaterThan(0));
    expect(pad.bottom, inInclusiveRange(16, 48));
  });

  testWidgets('keyboard open keeps the form sheet below a stable branding header',
      (tester) async {
    tester.view.physicalSize = const Size(390, 844);
    tester.view.devicePixelRatio = 1.0;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);

    Future<double> headerHeight({required double keyboard}) async {
      await tester.pumpWidget(
        MediaQuery(
          data: MediaQueryData(
            size: const Size(390, 844),
            viewInsets: EdgeInsets.only(bottom: keyboard),
            padding: const EdgeInsets.only(top: 24, bottom: 16),
          ),
          child: const MaterialApp(home: MemberRegistrationScreen()),
        ),
      );
      await tester.pumpAndSettle();
      return tester.getSize(find.byType(MobileAuthHeader)).height;
    }

    final closed = await headerHeight(keyboard: 0);
    final open = await headerHeight(keyboard: 320);
    expect(open, closeTo(closed, 1));

    final header = tester.getRect(find.byType(MobileAuthHeader));
    final sheet = tester.getRect(find.byKey(const ValueKey('member_registration_form_sheet')));
    expect(sheet.top, greaterThanOrEqualTo(header.bottom - 0.5));
    expect(sheet.bottom, lessThanOrEqualTo(844 - 320 + 1));

    // Scrolling the form must not move the branding band or let the sheet
    // climb into the decorative header.
    await tester.drag(find.byType(SingleChildScrollView).first, const Offset(0, -180));
    await tester.pumpAndSettle();

    final headerAfter = tester.getRect(find.byType(MobileAuthHeader));
    final sheetAfter = tester.getRect(find.byKey(const ValueKey('member_registration_form_sheet')));
    expect(sheetAfter.top, greaterThanOrEqualTo(headerAfter.bottom - 0.5));
    expect(sheetAfter.bottom, lessThanOrEqualTo(844 - 320 + 1));
    expect(find.text('Password'), findsOneWidget);
    expect(find.byIcon(Icons.visibility_outlined), findsWidgets);
  });
}
