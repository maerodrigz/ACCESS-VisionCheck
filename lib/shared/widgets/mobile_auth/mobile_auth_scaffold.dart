import 'package:flutter/material.dart';
import 'package:access_mobile/shared/themes/theme.dart';
import 'package:access_mobile/shared/widgets/mobile_auth/mobile_auth_constants.dart';
import 'package:access_mobile/shared/widgets/mobile_auth/mobile_auth_fixed_background.dart';
import 'package:access_mobile/shared/widgets/mobile_auth/mobile_auth_header.dart';

/// Shared mobile auth layout: header + body (scrollable for long forms, fixed for sign-in).
class MobileAuthScaffold extends StatelessWidget {
  const MobileAuthScaffold({
    super.key,
    required this.body,
    this.scrollable = true,
    this.headerHeightFactor = MobileAuthConstants.headerHeightFactor,
    this.fixedViewport = false,
    this.backgroundAsset,
    this.pinFormBelowHeader = false,
    this.formSheetKey,
  });

  final Widget body;
  final bool scrollable;

  /// Used when [scrollable] is true (registration screens).
  final double headerHeightFactor;

  /// Sign-in: hero + white form sheet above the keyboard.
  final bool fixedViewport;

  /// Full-screen decorative background (sign-in art); header and form stay as widgets on top.
  final String? backgroundAsset;

  /// Member registration: keep the branding band fixed and scroll only inside
  /// the white sheet below it, including while the keyboard is open.
  final bool pinFormBelowHeader;

  final Key? formSheetKey;

  double _headerHeight(double screenHeight, {required bool keyboardOpen}) {
    final imageBacked = backgroundAsset != null && backgroundAsset!.isNotEmpty;
    if (fixedViewport || imageBacked) {
      // Other scrollable sign-up screens may compact the hero while typing.
      // Pinned registration keeps the closed header height so fields cannot
      // slide into the decorative art.
      if (keyboardOpen && scrollable && !fixedViewport && !pinFormBelowHeader) {
        final h = screenHeight * 0.16;
        return h.clamp(88.0, 132.0);
      }
      final h = screenHeight * MobileAuthConstants.signInHeaderHeightFactor;
      return h.clamp(
        MobileAuthConstants.signInHeaderMinHeight,
        MobileAuthConstants.signInHeaderMaxHeight,
      );
    }
    if (keyboardOpen && scrollable && !pinFormBelowHeader) {
      final h = screenHeight * (headerHeightFactor * 0.55);
      return h.clamp(96.0, 160.0);
    }
    final h = screenHeight * headerHeightFactor;
    return h.clamp(200, 280);
  }

  /// Mobile sign-up flows: same midnight scanner background as sign-in.
  factory MobileAuthScaffold.signUp({
    required Widget body,
    bool pinFormBelowHeader = false,
    Key? formSheetKey,
  }) {
    return MobileAuthScaffold(
      backgroundAsset: MobileAuthConstants.signInBackgroundAsset,
      pinFormBelowHeader: pinFormBelowHeader,
      formSheetKey: formSheetKey,
      body: body,
    );
  }

  @override
  Widget build(BuildContext context) {
    final media = MediaQuery.of(context);
    final imageBacked = backgroundAsset != null && backgroundAsset!.isNotEmpty;
    final keyboardBottom = media.viewInsets.bottom;
    final keyboardOpen = keyboardBottom > 0;
    // Full layout height when resizeToAvoidBottomInset is false (sign-in art).
    final screenHeight = media.size.height;

    Widget column = Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        AnimatedContainer(
          duration: const Duration(milliseconds: 180),
          curve: Curves.easeOut,
          height: _headerHeight(screenHeight, keyboardOpen: keyboardOpen),
          child: MobileAuthHeader(
            compact: fixedViewport || imageBacked || keyboardOpen,
            imageBacked: imageBacked,
          ),
        ),
        Expanded(
          child: _bodySlot(
            body,
            keyboardBottom: keyboardBottom,
            bottomSafe: media.padding.bottom,
            imageBacked: imageBacked,
            pinFormBelowHeader: pinFormBelowHeader,
          ),
        ),
      ],
    );

    if (imageBacked) {
      // Sign-in (fixedViewport): keep false so the art stays full-bleed.
      // Registration (scrollable): also false, but the form viewport is padded
      // above the IME so focused fields can scroll into view correctly.
      return Scaffold(
        resizeToAvoidBottomInset: false,
        backgroundColor: MobileAuthConstants.midnightScaffoldColor,
        body: Stack(
          fit: StackFit.expand,
          alignment: Alignment.topCenter,
          clipBehavior: Clip.hardEdge,
          children: [
            MobileAuthFixedBackground(assetPath: backgroundAsset!),
            SafeArea(
              top: true,
              bottom: false,
              child: column,
            ),
          ],
        ),
      );
    }

    return Scaffold(
      backgroundColor: kSurface,
      resizeToAvoidBottomInset: true,
      body: ColoredBox(
        color: fixedViewport ? kSurface : kBg,
        child: column,
      ),
    );
  }

  Widget _bodySlot(
    Widget child, {
    required double keyboardBottom,
    required double bottomSafe,
    required bool imageBacked,
    required bool pinFormBelowHeader,
  }) {
    if (scrollable) {
      // Extra room past Terms / Create Account when the keyboard is open.
      final bottomPad = 28 + bottomSafe + (keyboardBottom > 0 ? 24 : 0);
      final scrollView = SingleChildScrollView(
        keyboardDismissBehavior: ScrollViewKeyboardDismissBehavior.onDrag,
        padding: EdgeInsets.fromLTRB(
          24,
          imageBacked ? 6 : 4,
          24,
          bottomPad,
        ),
        child: child,
      );

      // Pinned registration: opaque sheet clipped under the branding band.
      // The decorative header cannot paint over inputs, and inputs cannot
      // scroll into the art.
      final Widget sheet = pinFormBelowHeader
          ? ClipRect(
              child: ColoredBox(
                key: formSheetKey,
                color: kSurface,
                child: scrollView,
              ),
            )
          : scrollView;

      // Shrink the scroll viewport above the keyboard so a focused field
      // is not sitting behind the IME.
      if (keyboardBottom > 0) {
        return Padding(
          padding: EdgeInsets.only(bottom: keyboardBottom),
          child: sheet,
        );
      }
      return sheet;
    }

    const formPadding = EdgeInsets.fromLTRB(24, 2, 24, 4);
    // Room for IME + compact login toast clearance so password stays visible.
    final keyboardPad = keyboardBottom > 0 ? keyboardBottom + 24 + 56 : 0.0;

    final scrollChild = SingleChildScrollView(
      keyboardDismissBehavior: ScrollViewKeyboardDismissBehavior.onDrag,
      physics: const ClampingScrollPhysics(),
      padding: EdgeInsets.only(bottom: keyboardPad),
      child: Padding(
        padding: formPadding,
        child: child,
      ),
    );

    if (imageBacked) {
      return scrollChild;
    }

    final scrollChildWithMinHeight = LayoutBuilder(
      builder: (context, constraints) {
        final minBodyHeight = constraints.maxHeight - formPadding.vertical;
        return SingleChildScrollView(
          keyboardDismissBehavior: ScrollViewKeyboardDismissBehavior.onDrag,
          physics: const ClampingScrollPhysics(),
          child: Padding(
            padding: formPadding,
            child: ConstrainedBox(
              constraints: BoxConstraints(
                minHeight: minBodyHeight > 0 ? minBodyHeight : 0,
              ),
              child: child,
            ),
          ),
        );
      },
    );

    return ClipRRect(
      borderRadius: const BorderRadius.vertical(top: Radius.circular(20)),
      child: ColoredBox(
        color: kSurface,
        child: scrollChildWithMinHeight,
      ),
    );
  }
}
