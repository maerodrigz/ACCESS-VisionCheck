import 'package:flutter/material.dart';
import 'package:access_mobile/shared/themes/theme.dart';

/// Shared form field styling for registration screens (mobile + web login flow).
class RegistrationFormField extends StatelessWidget {
  const RegistrationFormField({
    super.key,
    required this.label,
    required this.controller,
    this.hint,
    this.icon,
    this.keyboardType,
    this.obscureText = false,
    this.suffix,
    this.maxLines = 1,
    this.validator,
    this.textInputAction,
    this.onFieldSubmitted,
    this.enabled = true,
    this.onChanged,
    this.mobileAuthStyle = false,
    this.focusNode,
    this.fieldKey,
    this.scrollPadding,
  });

  final String label;
  final TextEditingController controller;
  final String? hint;
  final IconData? icon;
  final TextInputType? keyboardType;
  final bool obscureText;
  final Widget? suffix;
  final int maxLines;
  final String? Function(String?)? validator;
  final TextInputAction? textInputAction;
  final void Function(String)? onFieldSubmitted;
  final bool enabled;
  final void Function(String)? onChanged;
  final bool mobileAuthStyle;
  final FocusNode? focusNode;
  final Key? fieldKey;

  /// Extra inset so Flutter scrolls the focused field above the Android keyboard.
  final EdgeInsets? scrollPadding;

  /// Modest inset. The registration sheet already ends above the keyboard,
  /// so a large bottom pad would shove the focused field into the header.
  static const EdgeInsets mobileAuthFieldScrollPadding =
      EdgeInsets.fromLTRB(20, 20, 20, 28);

  @override
  Widget build(BuildContext context) {
    final radius = mobileAuthStyle ? 12.0 : 10.0;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Text(
          label,
          style: TextStyle(
            color: mobileAuthStyle ? kTextPrimary : kTextSecondary,
            fontSize: mobileAuthStyle ? 13 : 12,
            fontWeight: FontWeight.w600,
          ),
        ),
        const SizedBox(height: 6),
        TextFormField(
          key: fieldKey,
          controller: controller,
          focusNode: focusNode,
          keyboardType: keyboardType,
          obscureText: obscureText,
          maxLines: maxLines,
          enabled: enabled,
          validator: validator,
          textInputAction: textInputAction,
          onFieldSubmitted: onFieldSubmitted,
          onChanged: onChanged,
          scrollPadding: scrollPadding ??
              (mobileAuthStyle
                  ? mobileAuthFieldScrollPadding
                  : const EdgeInsets.all(20)),
          decoration: InputDecoration(
            hintText: hint,
            prefixIcon: icon != null
                ? Icon(icon, color: kTextSecondary, size: 18)
                : null,
            suffixIcon: suffix,
            filled: true,
            fillColor: mobileAuthStyle ? kSurface : kSurfaceAlt,
            isDense: true,
            contentPadding: EdgeInsets.symmetric(
              horizontal: 14,
              vertical: mobileAuthStyle ? 14 : 13,
            ),
            border: OutlineInputBorder(
              borderRadius: BorderRadius.circular(radius),
              borderSide: const BorderSide(color: kBorder),
            ),
            enabledBorder: OutlineInputBorder(
              borderRadius: BorderRadius.circular(radius),
              borderSide: const BorderSide(color: kBorder),
            ),
            focusedBorder: OutlineInputBorder(
              borderRadius: BorderRadius.circular(radius),
              borderSide: BorderSide(color: mobileAuthStyle ? kCyan : kAccent, width: 1.5),
            ),
            errorBorder: OutlineInputBorder(
              borderRadius: BorderRadius.circular(radius),
              borderSide: const BorderSide(color: kRed),
            ),
          ),
        ),
      ],
    );
  }
}

class RegistrationTypeCard extends StatelessWidget {
  const RegistrationTypeCard({
    super.key,
    required this.title,
    required this.subtitle,
    required this.icon,
    required this.onTap,
    this.mobileAuthStyle = false,
  });

  final String title;
  final String subtitle;
  final IconData icon;
  final VoidCallback onTap;
  final bool mobileAuthStyle;

  @override
  Widget build(BuildContext context) {
    final radius = mobileAuthStyle ? 12.0 : 14.0;
    return Material(
      color: kSurface,
      borderRadius: BorderRadius.circular(radius),
      child: InkWell(
        onTap: onTap,
        borderRadius: BorderRadius.circular(radius),
        child: Container(
          padding: const EdgeInsets.all(16),
          decoration: BoxDecoration(
            borderRadius: BorderRadius.circular(radius),
            border: Border.all(color: kBorder),
            boxShadow: [
              BoxShadow(
                color: Colors.black.withValues(alpha: 0.04),
                blurRadius: 8,
                offset: const Offset(0, 2),
              ),
            ],
          ),
          child: Row(
            children: [
              Container(
                width: 48,
                height: 48,
                decoration: BoxDecoration(
                  color: mobileAuthStyle
                      ? kCyanDim
                      : kAccent.withValues(alpha: 0.1),
                  borderRadius: BorderRadius.circular(12),
                ),
                child: Icon(
                  icon,
                  color: mobileAuthStyle ? kCyan : kAccent,
                  size: 26,
                ),
              ),
              const SizedBox(width: 14),
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(
                      title,
                      style: const TextStyle(
                        color: kTextPrimary,
                        fontSize: 15,
                        fontWeight: FontWeight.w700,
                      ),
                    ),
                    const SizedBox(height: 4),
                    Text(
                      subtitle,
                      style: const TextStyle(
                        color: kTextSecondary,
                        fontSize: 12,
                        height: 1.35,
                      ),
                    ),
                  ],
                ),
              ),
              const Icon(Icons.chevron_right_rounded, color: kIconInactive),
            ],
          ),
        ),
      ),
    );
  }
}

/// Registration form validators.
class RegistrationValidators {
  RegistrationValidators._();

  static final _emailRe = RegExp(r'^[\w.\-+]+@[\w.\-]+\.[A-Za-z]{2,}$');

  static String? required(String? v, {String label = 'This field'}) {
    if (v == null || v.trim().isEmpty) return '$label is required';
    return null;
  }

  static String? email(String? v) {
    final req = required(v, label: 'Email');
    if (req != null) return req;
    if (!_emailRe.hasMatch(v!.trim())) return 'Enter a valid email address';
    return null;
  }

  static String? password(String? v) {
    final req = required(v, label: 'Password');
    if (req != null) return req;
    if (v!.length < 6) return 'Password must be at least 6 characters';
    return null;
  }

  static String? confirmPassword(String? v, String password) {
    final req = required(v, label: 'Confirm password');
    if (req != null) return req;
    if (v != password) return 'Passwords do not match';
    return null;
  }

  /// Philippine mobile: 09XXXXXXXXX, +639XXXXXXXXX, or 9XXXXXXXXX.
  static String? philippineMobile(String? v) {
    final req = required(v, label: 'Mobile number');
    if (req != null) return req;
    final digits = v!.replaceAll(RegExp(r'\D'), '');
    var local = digits;
    if (local.startsWith('63')) {
      local = local.substring(2);
    } else if (local.startsWith('0')) {
      local = local.substring(1);
    }
    if (!local.startsWith('9') || local.length != 10) {
      return 'Enter a valid Philippine mobile number (09XX XXX XXXX)';
    }
    return null;
  }
}
