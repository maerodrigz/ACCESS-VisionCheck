import 'package:flutter/material.dart';

import 'package:access_mobile/shared/themes/theme.dart';
import 'package:access_mobile/shared/models/member_review_status.dart';
import 'package:access_mobile/shared/models/photo_evaluation_result.dart';
import 'package:access_mobile/shared/utils/camera_provenance_member_evidence.dart';

/// Member-facing integrity banner copy (automated PROBE vs final admin decision).
class MemberIntegrityBannerModel {
  const MemberIntegrityBannerModel({
    required this.heading,
    required this.subtitle,
    required this.detail,
    required this.colorKind,
    required this.iconKind,
    this.secondaryAutomatedLine,
    this.showPendingReviewFooter = false,
    this.pendingReviewFooter,
  });

  final String heading;
  final String subtitle;
  final String detail;
  final MemberIntegrityColorKind colorKind;
  final MemberIntegrityIconKind iconKind;
  final String? secondaryAutomatedLine;
  final bool showPendingReviewFooter;
  final String? pendingReviewFooter;
}

enum MemberIntegrityColorKind { green, yellow, red, accent, neutral }

enum MemberIntegrityIconKind { verified, warning, ai, pending, neutral }

/// Member-facing AI classification (aligned with admin-web outcome labels).
/// Does not invent thresholds; maps existing detector verdicts/risk bands only.
String memberAutomatedAiRiskTierLabel(AiDetectionResult automated) {
  if (automated.isDeferredAuthenticity) return 'Requires Manual Review';
  if (automated.isAiAnalysisUnavailable) return 'Requires Manual Review';
  final risk = (automated.visualRiskLevel ?? automated.riskLevel ?? '').toLowerCase();
  if (automated.isAiGenerated || risk == 'high') return 'AI Detected';
  if (automated.isSuspicious || risk == 'suspicious' || risk == 'medium') {
    return 'Suspicious';
  }
  if (risk == 'low' || automated.isLowProbeRisk) return 'No AI Detected';
  if (automated.requiresReview && !automated.isLowProbeRisk) {
    return 'Requires Manual Review';
  }
  return 'No AI Detected';
}

/// Source provenance label from existing backend outcome/strength only.
/// Does not treat Android version, codec, timestamps, or make/model tags as proof
/// of original capture. "Partially Verified" / "Unverified" are metadata states.
String memberSourceProvenanceStatusLabel(AiDetectionResult automated) {
  final outcome = (automated.provenancePolicyOutcome ?? '').toLowerCase();
  final strength = (automated.cameraProvenanceStrength ?? '').toLowerCase();

  if (outcome == 'source_partially_verified' || strength == 'partial') {
    return 'Partially Verified';
  }
  if (outcome == 'source_unverified' || strength == 'absent') {
    return 'Unverified';
  }
  if (strength == 'strong' || outcome == 'low_ai_risk') {
    // Claimed container/EXIF device tags only — not confirmed original capture.
    return 'Device metadata present';
  }
  return 'Unknown';
}

/// Admin workflow label for the separated integrity strip (display only).
String memberAdminVerificationStatusLabel({
  required AiDetectionResult automated,
  String? adminReviewStatus,
}) {
  if (MemberReviewStatus.isReuploadRequested(adminReviewStatus)) {
    return 'Re-upload Required';
  }
  if (MemberReviewStatus.isAdminRejected(adminReviewStatus)) {
    return 'Rejected';
  }
  if (MemberReviewStatus.isAdminConfirmedHuman(adminReviewStatus) ||
      MemberReviewStatus.isAcceptedWithWarning(adminReviewStatus)) {
    return 'Verified';
  }
  // Confirmed / high AI is auto-classified — not an admin wait state.
  if (automated.isAiGenerated ||
      (automated.riskLevel ?? '').toLowerCase() == 'high' ||
      MemberReviewStatus.isAdminConfirmedAi(adminReviewStatus)) {
    return 'Not required';
  }
  if (MemberReviewStatus.isAutomatedLowAiRisk(adminReviewStatus) &&
      !memberShowOverallMediaUnderReview(
        automated: automated,
        adminReviewStatus: adminReviewStatus,
      )) {
    return 'Not required';
  }
  if (memberShowOverallMediaUnderReview(
        automated: automated,
        adminReviewStatus: adminReviewStatus,
      ) ||
      automated.isAiAnalysisUnavailable ||
      automated.isDeferredAuthenticity) {
    return 'Requires Manual Review';
  }
  return 'Not required';
}

/// Separated AI risk / source provenance / admin verification (existing fields only).
class MemberSeparatedIntegrityStatus {
  const MemberSeparatedIntegrityStatus({
    required this.aiRiskLabel,
    required this.sourceProvenanceLabel,
    required this.adminVerificationLabel,
  });

  final String aiRiskLabel;
  final String sourceProvenanceLabel;
  final String adminVerificationLabel;
}

MemberSeparatedIntegrityStatus memberSeparatedIntegrityStatus({
  required AiDetectionResult automated,
  String? adminReviewStatus,
}) {
  return MemberSeparatedIntegrityStatus(
    aiRiskLabel: memberAutomatedAiRiskTierLabel(automated),
    sourceProvenanceLabel: memberSourceProvenanceStatusLabel(automated),
    adminVerificationLabel: memberAdminVerificationStatusLabel(
      automated: automated,
      adminReviewStatus: adminReviewStatus,
    ),
  );
}

/// Member-facing automated integrity tier (copy only; thresholds unchanged).
String memberAutomatedIntegrityTierLabel(AiDetectionResult automated) {
  return memberAutomatedAiRiskTierLabel(automated);
}

/// Synthetic-media probability (0–1) for member-facing AI score on photo/video practice evals.
double? memberSyntheticAiProbability(AiDetectionResult automated) {
  if (automated.isAiAnalysisUnavailable || automated.isDeferredAuthenticity) {
    return null;
  }
  if (automated.probability != null) return automated.probability;
  final exif = automated.exifMetadata;
  if (exif != null) {
    final visual = exif['visual_ai_probability'];
    if (visual is num) return visual.toDouble();
    final raw = exif['raw_detector_probability'];
    if (raw is num) return raw.toDouble();
  }
  return null;
}

String formatMemberAiProbabilityPercent(AiDetectionResult automated) {
  final p = memberSyntheticAiProbability(automated);
  if (p == null) return 'N/A';
  final pct = p * 100;
  return '${pct.toStringAsFixed(1)}%';
}

bool memberPracticePhotoOrVideoMediaType(String? mediaType) {
  final mt = (mediaType ?? '').trim().toLowerCase();
  if (mt.isEmpty) return true;
  return mt == 'photo' || mt == 'video';
}

/// Member-facing AI card companion line. Raw "AI Score" is not shown in member UI.
String? memberFacingAiScoreLine(AiDetectionResult automated) {
  return null;
}

bool memberShouldHideIntegrityOnlyReviewCard({
  required PhotoEvaluationResult result,
  String? adminReviewStatus,
}) {
  if (MemberReviewStatus.isReuploadRequested(adminReviewStatus)) return false;
  if (result.aiDetection.isAiGenerated) return false;
  if (!result.scoresHeldForReview) return false;
  return memberShowOverallMediaUnderReview(
    automated: result.aiDetection,
    adminReviewStatus: adminReviewStatus,
  );
}

String memberOverallReviewPanelDetail({PhotoEvaluationResult? result}) {
  var detail =
      'Administrative review is required before this submission is finalized. '
      'Scores, feedback, and XP remain pending until an officer completes review.';
  if (result != null &&
      result.xpPendingEffective &&
      result.xpPointsPreviewEffective > 0) {
    detail +=
        ' Up to ${result.xpPointsPreviewEffective} XP may be awarded after review if approved.';
  }
  return detail;
}

bool memberShowOverallMediaUnderReview({
  required AiDetectionResult automated,
  String? adminReviewStatus,
}) {
  if (MemberReviewStatus.isFinalAdminDecision(adminReviewStatus)) return false;
  if (MemberReviewStatus.isAutomatedLowAiRisk(adminReviewStatus)) return false;
  // High AI / AI Detected is auto-classified; do not show Pending Verification.
  if (automated.isAiGenerated || (automated.riskLevel ?? '').toLowerCase() == 'high') {
    return false;
  }
  return automated.requiresReview ||
      MemberReviewStatus.isReviewPending(adminReviewStatus);
}

bool memberShowCameraProvenancePanel({
  required AiDetectionResult automated,
  String? adminReviewStatus,
}) {
  if (MemberReviewStatus.isFinalAdminDecision(adminReviewStatus)) return false;
  if (!automated.requiresReview && !MemberReviewStatus.isReviewPending(adminReviewStatus)) {
    return false;
  }
  return automated.isSourceUnverified || automated.isCameraProvenancePartial;
}

/// Positive AI + provenance wording only when automated results already justify both.
bool memberQualifiesForCameraCapturedPositiveMessage({
  required AiDetectionResult automated,
  String? adminReviewStatus,
}) {
  if (MemberReviewStatus.isFinalAdminDecision(adminReviewStatus)) return false;
  if (memberAutomatedAiRiskTierLabel(automated) != 'No AI Detected') return false;
  if (memberShowCameraProvenancePanel(
    automated: automated,
    adminReviewStatus: adminReviewStatus,
  )) {
    return false;
  }
  if (!automated.isCameraProvenanceStrong) return false;
  if (automated.isCameraProvenancePartial || automated.isSourceUnverified) return false;
  return true;
}

bool memberLowAiWithCameraVerificationPending({
  required AiDetectionResult automated,
  String? adminReviewStatus,
}) {
  if (memberAutomatedAiRiskTierLabel(automated) != 'No AI Detected') return false;
  return memberShowCameraProvenancePanel(
    automated: automated,
    adminReviewStatus: adminReviewStatus,
  );
}

MemberIntegrityPanelModel memberCameraProvenanceAdminCompletedPanelModel() {
  return const MemberIntegrityPanelModel(
    sectionTitle: 'Camera Metadata / Provenance',
    tierLabel: 'Administrator verification completed',
    detail:
        'An administrator completed review using the available evidence. '
        'This reflects an administrative decision, not new automated metadata extraction.',
    colorKind: MemberIntegrityColorKind.green,
    iconKind: MemberIntegrityIconKind.verified,
  );
}

/// Admin queue / outcome only (independent of AI risk and camera metadata tiers).
MemberIntegrityPanelModel? memberAdminVerificationPanelModel({
  required AiDetectionResult automated,
  String? adminReviewStatus,
  PhotoEvaluationResult? evaluationResult,
}) {
  if (MemberReviewStatus.isAutomatedLowAiRisk(adminReviewStatus)) {
    return null;
  }

  const sectionTitle = 'Admin Verification Status';

  if (MemberReviewStatus.isFinalAdminDecision(adminReviewStatus)) {
    if (MemberReviewStatus.isAdminConfirmedHuman(adminReviewStatus)) {
      return const MemberIntegrityPanelModel(
        sectionTitle: sectionTitle,
        tierLabel: 'Verified as human',
        detail:
            'An administrator verified this submission as human-captured. '
            'This is separate from the automated AI risk and camera metadata results below.',
        colorKind: MemberIntegrityColorKind.green,
        iconKind: MemberIntegrityIconKind.verified,
      );
    }
    if (MemberReviewStatus.isAdminConfirmedAi(adminReviewStatus) ||
        MemberReviewStatus.isAdminRejected(adminReviewStatus)) {
      return const MemberIntegrityPanelModel(
        sectionTitle: sectionTitle,
        tierLabel: 'Admin review complete',
        detail:
            'An administrator completed review and recorded the outcome below. '
            'This reflects an administrative decision, not a new automated scan.',
        colorKind: MemberIntegrityColorKind.red,
        iconKind: MemberIntegrityIconKind.ai,
      );
    }
    if (MemberReviewStatus.isAcceptedWithWarning(adminReviewStatus)) {
      return const MemberIntegrityPanelModel(
        sectionTitle: sectionTitle,
        tierLabel: 'Accepted with warning',
        detail: 'Your submission was reviewed and accepted with an admin warning on record.',
        colorKind: MemberIntegrityColorKind.yellow,
        iconKind: MemberIntegrityIconKind.warning,
      );
    }
    if (MemberReviewStatus.isReuploadRequested(adminReviewStatus)) {
      return const MemberIntegrityPanelModel(
        sectionTitle: sectionTitle,
        tierLabel: 'Reupload requested',
        detail: 'An administrator requested a new upload. See admin remarks if provided.',
        colorKind: MemberIntegrityColorKind.accent,
        iconKind: MemberIntegrityIconKind.neutral,
      );
    }
    return MemberIntegrityPanelModel(
      sectionTitle: sectionTitle,
      tierLabel: 'Admin review complete',
      detail: memberIntegrityBannerModel(
        automated: automated,
        adminReviewStatus: adminReviewStatus,
      ).detail,
      colorKind: MemberIntegrityColorKind.neutral,
      iconKind: MemberIntegrityIconKind.verified,
    );
  }

  if (!memberShowOverallMediaUnderReview(
    automated: automated,
    adminReviewStatus: adminReviewStatus,
  )) {
    return null;
  }

  return MemberIntegrityPanelModel(
    sectionTitle: sectionTitle,
    tierLabel: 'Requires Manual Review',
    detail:
        'This submission is waiting for an administrator to complete verification. '
        '${memberOverallReviewPanelDetail(result: evaluationResult)}',
    colorKind: MemberIntegrityColorKind.yellow,
    iconKind: MemberIntegrityIconKind.pending,
  );
}

/// Overall submission workflow label (evaluations list and summary chips).
String memberSubmissionWorkflowStatusLabel({
  required AiDetectionResult automated,
  String? adminReviewStatus,
}) {
  if (automated.isDeferredAuthenticity) return 'Processing';
  if (MemberReviewStatus.isReuploadRequested(adminReviewStatus)) {
    return 'Re-upload Required';
  }
  if (MemberReviewStatus.isAdminRejected(adminReviewStatus)) return 'Rejected';
  if (MemberReviewStatus.isAdminConfirmedHuman(adminReviewStatus)) return 'Verified';
  if (MemberReviewStatus.isAcceptedWithWarning(adminReviewStatus)) return 'Verified';
  if (MemberReviewStatus.isAdminConfirmedAi(adminReviewStatus) ||
      automated.isAiGenerated ||
      (automated.riskLevel ?? '').toLowerCase() == 'high') {
    return 'AI Detected';
  }
  if (MemberReviewStatus.isAutomatedLowAiRisk(adminReviewStatus) &&
      !memberShowOverallMediaUnderReview(
        automated: automated,
        adminReviewStatus: adminReviewStatus,
      )) {
    return 'No AI Detected';
  }
  if (memberShowOverallMediaUnderReview(
    automated: automated,
    adminReviewStatus: adminReviewStatus,
  )) {
    return 'Requires Manual Review';
  }
  if (automated.isAiAnalysisUnavailable) return 'Requires Manual Review';
  if (automated.isSuspicious ||
      (automated.riskLevel ?? '').toLowerCase() == 'suspicious') {
    return 'Suspicious';
  }
  return 'No AI Detected';
}

bool memberProvenancePartialAndroidPendingReview({
  required AiDetectionResult automated,
  String? adminReviewStatus,
}) {
  if (MemberReviewStatus.isFinalAdminDecision(adminReviewStatus)) return false;
  if (memberAutomatedAiRiskTierLabel(automated) != 'No AI Detected') return false;
  if (!automated.isProvenancePartialAndroidHold) return false;
  return memberShowOverallMediaUnderReview(
    automated: automated,
    adminReviewStatus: adminReviewStatus,
  );
}

/// Camera metadata classification on the result screen (including after admin verification).
bool memberShowCameraMetadataPanel({
  required AiDetectionResult automated,
  String? adminReviewStatus,
}) {
  if (automated.isCameraProvenancePartial ||
      automated.isSourceUnverified ||
      automated.isCameraProvenanceAbsent) {
    return true;
  }
  if (automated.isCameraProvenanceStrong &&
      !memberShowOverallMediaUnderReview(
        automated: automated,
        adminReviewStatus: adminReviewStatus,
      )) {
    return true;
  }
  return false;
}

MemberIntegrityPanelModel memberCameraProvenancePanelModel({
  required AiDetectionResult automated,
  String? adminReviewStatus,
}) {
  const sectionTitle = 'Camera Metadata / Provenance';
  final evidenceLines = memberCameraProvenanceEvidenceLines(automated);
  final isVideo = memberAiDetectionIsVideoContainerProvenance(automated);
  final adminComplete = MemberReviewStatus.isFinalAdminDecision(adminReviewStatus);
  final reviewPending = memberShowOverallMediaUnderReview(
    automated: automated,
    adminReviewStatus: adminReviewStatus,
  );

  if (automated.isCameraProvenancePartial) {
    final detail = isVideo
        ? 'Recording metadata was detected (such as timestamp or Android version), but camera manufacturer and model are not available in this file. '
            'Incomplete metadata does not mean the video is AI-generated. '
            'Android version, codec, and timestamps are not proof of original camera capture.'
        : 'Some camera metadata is present, but manufacturer and model information is incomplete or missing in this file. '
            'Incomplete metadata does not mean the photo is AI-generated. '
            'Timestamps and software tags are not proof of original camera capture.';
    if (reviewPending && !adminComplete) {
      return MemberIntegrityPanelModel(
        sectionTitle: sectionTitle,
        tierLabel: 'Partially Verified',
        detail: '$detail Administrator verification is still required.',
        colorKind: MemberIntegrityColorKind.yellow,
        iconKind: MemberIntegrityIconKind.warning,
        evidenceLines: evidenceLines,
      );
    }
    return MemberIntegrityPanelModel(
      sectionTitle: sectionTitle,
      tierLabel: 'Partially Verified',
      detail: detail,
      colorKind: MemberIntegrityColorKind.yellow,
      iconKind: MemberIntegrityIconKind.warning,
      evidenceLines: evidenceLines,
    );
  }

  if (automated.isCameraProvenanceStrong) {
    return MemberIntegrityPanelModel(
      sectionTitle: sectionTitle,
      tierLabel: 'Device metadata present',
      detail:
          'Device make/model tags and creation time were present in this file. '
          'These are unverified metadata claims and do not by themselves prove original camera capture.',
      colorKind: MemberIntegrityColorKind.green,
      iconKind: MemberIntegrityIconKind.verified,
      evidenceLines: evidenceLines,
    );
  }

  final absentDetail =
      'No reliable original camera provenance was found in this file. '
      'This is not a claim that the media is AI-generated.';
  return MemberIntegrityPanelModel(
    sectionTitle: sectionTitle,
    tierLabel: 'Unverified',
    detail: reviewPending && !adminComplete
        ? '$absentDetail Administrator verification is still required.'
        : absentDetail,
    colorKind: MemberIntegrityColorKind.yellow,
    iconKind: MemberIntegrityIconKind.warning,
    evidenceLines: evidenceLines,
  );
}

MemberIntegrityPanelModel memberAiAuthenticityPanelModel({
  required AiDetectionResult automated,
  String? adminReviewStatus,
}) {
  const sectionTitle = 'AI Authenticity Assessment';

  if (MemberReviewStatus.isFinalAdminDecision(adminReviewStatus)) {
    final tier = memberIntegrityTierLabel(
      automated: automated,
      adminReviewStatus: adminReviewStatus,
    );
    final detail = MemberReviewStatus.isAdminConfirmedHuman(adminReviewStatus)
        ? 'An administrator completed review using the available evidence. '
            'This reflects an administrative decision, not a new automated scan.'
        : MemberReviewStatus.isAdminConfirmedAi(adminReviewStatus) ||
                MemberReviewStatus.isAdminRejected(adminReviewStatus)
            ? 'An administrator completed review and recorded the outcome below. '
                'This reflects an administrative decision, not a new automated scan.'
            : memberIntegrityBannerModel(
                automated: automated,
                adminReviewStatus: adminReviewStatus,
              ).detail;
    return MemberIntegrityPanelModel(
      sectionTitle: sectionTitle,
      tierLabel: tier == 'No AI Detected' && automated.isCameraProvenanceStrong
          ? 'Consistent with Camera-Captured Media'
          : tier,
      detail: detail,
      colorKind: tier == 'AI Detected'
          ? MemberIntegrityColorKind.red
          : tier == 'Suspicious'
              ? MemberIntegrityColorKind.yellow
              : MemberIntegrityColorKind.green,
      iconKind: tier == 'AI Detected'
          ? MemberIntegrityIconKind.ai
          : tier == 'Suspicious'
              ? MemberIntegrityIconKind.warning
              : MemberIntegrityIconKind.verified,
      statsLine: memberFacingAiScoreLine(automated),
    );
  }

  if (automated.isAiAnalysisUnavailable) {
    return MemberIntegrityPanelModel(
      sectionTitle: sectionTitle,
      tierLabel: 'Analysis Unavailable',
      detail:
          'AI authenticity analysis could not be completed. '
          "The media's origin cannot be assessed using the available AI result.",
      colorKind: MemberIntegrityColorKind.yellow,
      iconKind: MemberIntegrityIconKind.warning,
    );
  }

  if (automated.isDeferredAuthenticity) {
    return MemberIntegrityPanelModel(
      sectionTitle: sectionTitle,
      tierLabel: 'Analysis pending',
      detail: automated.detail,
      colorKind: MemberIntegrityColorKind.accent,
      iconKind: MemberIntegrityIconKind.pending,
    );
  }

  final aiTier = memberAutomatedAiRiskTierLabel(automated);

  if (memberQualifiesForCameraCapturedPositiveMessage(
    automated: automated,
    adminReviewStatus: adminReviewStatus,
  )) {
    return MemberIntegrityPanelModel(
      sectionTitle: sectionTitle,
      tierLabel: 'Consistent with Camera-Captured Media',
      detail:
          'AI analysis indicates low AI-generation risk, and device metadata tags were present. '
          'Metadata tags are unverified claims and do not by themselves prove original camera capture.',
      colorKind: MemberIntegrityColorKind.green,
      iconKind: MemberIntegrityIconKind.verified,
      statsLine: memberFacingAiScoreLine(automated),
    );
  }

  if (memberLowAiWithCameraVerificationPending(
    automated: automated,
    adminReviewStatus: adminReviewStatus,
  )) {
    return MemberIntegrityPanelModel(
      sectionTitle: sectionTitle,
      tierLabel: 'No AI Detected',
      detail:
          'AI analysis indicates low AI-generation risk. '
          'Camera metadata is assessed separately below and does not change this AI screening result.',
      colorKind: MemberIntegrityColorKind.green,
      iconKind: MemberIntegrityIconKind.verified,
      statsLine: memberFacingAiScoreLine(automated),
    );
  }

  if (aiTier == 'AI Detected') {
    return MemberIntegrityPanelModel(
      sectionTitle: sectionTitle,
      tierLabel: 'AI Detected',
      detail:
          'Automated screening classified this upload as AI Detected under current policy. '
          'Quality coaching and XP are not awarded for AI Detected submissions.',
      colorKind: MemberIntegrityColorKind.red,
      iconKind: MemberIntegrityIconKind.ai,
      statsLine: memberFacingAiScoreLine(automated),
    );
  }

  if (aiTier == 'Suspicious') {
    return MemberIntegrityPanelModel(
      sectionTitle: sectionTitle,
      tierLabel: 'Suspicious',
      detail:
          'The analysis detected patterns that require further verification. '
          'Administrative review is recommended.',
      colorKind: MemberIntegrityColorKind.yellow,
      iconKind: MemberIntegrityIconKind.warning,
      statsLine: memberFacingAiScoreLine(automated),
    );
  }

  if (aiTier == 'No AI Detected') {
    return MemberIntegrityPanelModel(
      sectionTitle: sectionTitle,
      tierLabel: 'No AI Detected',
      detail:
          'AI analysis indicates low AI-generation risk. '
          'This is a screening result only and does not verify capture source by itself.',
      colorKind: MemberIntegrityColorKind.green,
      iconKind: MemberIntegrityIconKind.verified,
      statsLine: memberFacingAiScoreLine(automated),
    );
  }

  return MemberIntegrityPanelModel(
    sectionTitle: sectionTitle,
    tierLabel: aiTier,
    detail: automated.detail.isNotEmpty ? automated.detail : 'Automated authenticity screening is in progress.',
    colorKind: MemberIntegrityColorKind.accent,
    iconKind: MemberIntegrityIconKind.pending,
    statsLine: memberFacingAiScoreLine(automated),
  );
}

class MemberIntegrityPanelModel {
  const MemberIntegrityPanelModel({
    required this.sectionTitle,
    required this.tierLabel,
    required this.detail,
    required this.colorKind,
    required this.iconKind,
    this.statsLine,
    this.evidenceLines = const [],
  });

  final String sectionTitle;
  final String tierLabel;
  final String detail;
  final MemberIntegrityColorKind colorKind;
  final MemberIntegrityIconKind iconKind;
  final String? statsLine;
  final List<String> evidenceLines;
}

/// Tier label for saved evaluations (admin review + automated PROBE).
/// Compact list-row label (Evaluations tab): overall review gate vs AI-only tier.
String memberEvaluationListIntegrityLabel({
  required AiDetectionResult automated,
  String? adminReviewStatus,
}) {
  return memberSubmissionWorkflowStatusLabel(
    automated: automated,
    adminReviewStatus: adminReviewStatus,
  );
}

String memberIntegrityTierLabel({
  required AiDetectionResult automated,
  String? adminReviewStatus,
}) {
  if (MemberReviewStatus.isFinalAdminDecision(adminReviewStatus)) {
    if (MemberReviewStatus.isAdminConfirmedHuman(adminReviewStatus)) {
      return 'No AI Detected';
    }
    if (MemberReviewStatus.isAdminConfirmedAi(adminReviewStatus) ||
        MemberReviewStatus.isAdminRejected(adminReviewStatus)) {
      return 'AI Detected';
    }
    return 'Suspicious';
  }
  if (MemberReviewStatus.isReviewPending(adminReviewStatus)) {
    return memberAutomatedAiRiskTierLabel(automated);
  }
  return memberAutomatedAiRiskTierLabel(automated);
}

Color memberIntegrityTierColor(String tierLabel) {
  switch (tierLabel) {
    case 'AI Detected':
      return kRed;
    case 'Suspicious':
    case 'Analysis unavailable':
    case 'Analysis Unavailable':
      return kYellow;
    case 'Analysis pending':
      return kAccent;
    case 'Under review':
    case 'Requires Manual Review':
    case 'Processing':
    case 'Re-upload Required':
      return kYellow;
    case 'No AI Detected':
    case 'Consistent with Camera-Captured Media':
    default:
      return kGreen;
  }
}

String automatedScreeningSecondaryLine(AiDetectionResult automated) {
  final pct =
      memberSyntheticAiProbability(automated) != null ? formatMemberAiProbabilityPercent(automated) : null;
  final band = _automatedBandLabel(automated);
  if (pct != null) {
    return 'Automated screening initially reported $band AI authenticity risk ($pct).';
  }
  return 'Automated screening initially reported $band AI authenticity risk.';
}

String _automatedBandLabel(AiDetectionResult ai) {
  final r = (ai.riskLevel ?? '').toLowerCase();
  if (r == 'high' || ai.isAiGenerated) return 'high';
  if (r == 'suspicious' || ai.isSuspicious) return 'elevated';
  if (r == 'low') return 'low';
  if (ai.isAiGenerated) return 'high';
  if (ai.isSuspicious) return 'elevated';
  return 'elevated';
}

MemberIntegrityBannerModel memberIntegrityBannerModel({
  required AiDetectionResult automated,
  String? adminReviewStatus,
  bool practiceFinalAutomatedCopy = false,
}) {
  final admin = adminReviewStatus;

  if (MemberReviewStatus.isAutomatedLowAiRisk(admin)) {
    return MemberIntegrityBannerModel(
      heading: 'No AI Detected',
      subtitle: 'Auto-cleared',
      detail:
          'Automated screening result: No AI Detected under current policy. '
          'Device metadata tags, when present, are unverified claims and are not proof of original capture. '
          'No administrator review is required for this submission.',
      colorKind: MemberIntegrityColorKind.green,
      iconKind: MemberIntegrityIconKind.verified,
      secondaryAutomatedLine: automatedScreeningSecondaryLine(automated),
    );
  }

  if (MemberReviewStatus.isFinalAdminDecision(admin)) {
    if (MemberReviewStatus.isAdminConfirmedHuman(admin)) {
      return MemberIntegrityBannerModel(
        heading: 'Human-Captured',
        subtitle: 'Confirmed by Admin',
        detail: 'This submission was reviewed and confirmed as human-captured.',
        colorKind: MemberIntegrityColorKind.green,
        iconKind: MemberIntegrityIconKind.verified,
        secondaryAutomatedLine: automatedScreeningSecondaryLine(automated),
      );
    }
    if (MemberReviewStatus.isAdminConfirmedAi(admin) || MemberReviewStatus.isAdminRejected(admin)) {
      return MemberIntegrityBannerModel(
        heading: 'AI Detected',
        subtitle: MemberReviewStatus.isAdminRejected(admin)
            ? 'Rejected'
            : 'Classified as AI-generated',
        detail: MemberReviewStatus.isAdminRejected(admin)
            ? 'An administrator rejected this submission after review.'
            : 'This upload is classified as AI Detected under current policy. '
                'Quality coaching and XP are not awarded for AI Detected submissions.',
        colorKind: MemberIntegrityColorKind.red,
        iconKind: MemberIntegrityIconKind.ai,
        secondaryAutomatedLine: automatedScreeningSecondaryLine(automated),
      );
    }
    if (MemberReviewStatus.isAcceptedWithWarning(admin)) {
      return MemberIntegrityBannerModel(
        heading: 'Accepted with Warning',
        subtitle: 'Admin Review Complete',
        detail: 'Your submission was reviewed and accepted with an admin warning on record.',
        colorKind: MemberIntegrityColorKind.yellow,
        iconKind: MemberIntegrityIconKind.warning,
        secondaryAutomatedLine: automatedScreeningSecondaryLine(automated),
      );
    }
    if (MemberReviewStatus.isReuploadRequested(admin)) {
      return MemberIntegrityBannerModel(
        heading: 'Reupload Requested',
        subtitle: 'Admin Review Complete',
        detail: 'An administrator requested a new upload. See admin remarks if provided.',
        colorKind: MemberIntegrityColorKind.accent,
        iconKind: MemberIntegrityIconKind.neutral,
        secondaryAutomatedLine: automatedScreeningSecondaryLine(automated),
      );
    }
  }

  if (automated.isDeferredAuthenticity && !practiceFinalAutomatedCopy) {
    return MemberIntegrityBannerModel(
      heading: 'AI Classification',
      subtitle: 'Pending save',
      detail: automated.detail,
      colorKind: MemberIntegrityColorKind.accent,
      iconKind: MemberIntegrityIconKind.pending,
    );
  }

  if (practiceFinalAutomatedCopy) {
    if (automated.isAiGenerated || (automated.riskLevel ?? '').toLowerCase() == 'high') {
      return MemberIntegrityBannerModel(
        heading: 'AI Classification',
        subtitle: 'High Risk — Review Required',
        detail:
            'The automated analysis found elevated AI-generation risk. '
            'Administrative review is required.',
        colorKind: MemberIntegrityColorKind.red,
        iconKind: MemberIntegrityIconKind.ai,
        showPendingReviewFooter: automated.requiresReview,
        pendingReviewFooter:
            'This submission may be flagged for officer review before it counts toward rankings.',
      );
    }
    if (automated.isSourceUnverified) {
      return MemberIntegrityBannerModel(
        heading: 'Source unverified',
        subtitle: 'Review required',
        detail: automated.detail.isNotEmpty
            ? automated.detail
            : 'No reliable original camera provenance was found. Administrative review is required.',
        colorKind: MemberIntegrityColorKind.yellow,
        iconKind: MemberIntegrityIconKind.warning,
        showPendingReviewFooter: true,
        pendingReviewFooter: 'This is not a claim that the media is AI-generated.',
      );
    }
    if (automated.isSuspicious || (automated.riskLevel ?? '').toLowerCase() == 'suspicious') {
      return MemberIntegrityBannerModel(
        heading: 'AI Classification',
        subtitle: 'Elevated Risk',
        detail:
            'The automated analysis found signals that require review. '
            'This result is not definitive proof of AI generation.',
        colorKind: MemberIntegrityColorKind.yellow,
        iconKind: MemberIntegrityIconKind.warning,
        showPendingReviewFooter: automated.requiresReview,
        pendingReviewFooter: 'Officers may review this submission for authenticity.',
      );
    }
    return MemberIntegrityBannerModel(
      heading: 'AI Classification',
      subtitle: 'Low Risk',
      detail:
          'No elevated AI-generation risk was detected by the automated analysis. '
          'This is a risk assessment, not proof of origin.',
      colorKind: MemberIntegrityColorKind.green,
      iconKind: MemberIntegrityIconKind.verified,
    );
  }

  if (memberProvenancePartialAndroidPendingReview(
    automated: automated,
    adminReviewStatus: admin,
  )) {
    return MemberIntegrityBannerModel(
      heading: 'Requires Manual Review',
      subtitle: 'No AI Detected',
      detail:
          'Automated screening shows No AI Detected. Some Android recording metadata '
          'is present, but camera make and model are not in this file. This is not treated as '
          'AI-generated content. An officer must still confirm the file before scores and XP are released.',
      colorKind: MemberIntegrityColorKind.yellow,
      iconKind: MemberIntegrityIconKind.pending,
      showPendingReviewFooter: true,
      pendingReviewFooter:
          'Scores and XP stay pending until verification completes.',
      secondaryAutomatedLine: automatedScreeningSecondaryLine(automated),
    );
  }

  if (automated.isSourceUnverified && !MemberReviewStatus.isFinalAdminDecision(admin)) {
    return MemberIntegrityBannerModel(
      heading: 'Requires Manual Review',
      subtitle: 'Source metadata incomplete',
      detail: automated.detail.isNotEmpty
          ? automated.detail
          : 'No reliable original camera provenance was found. Administrative review is required.',
      colorKind: MemberIntegrityColorKind.yellow,
      iconKind: MemberIntegrityIconKind.warning,
      showPendingReviewFooter: true,
      pendingReviewFooter: 'This is not a claim that the media is AI-generated.',
    );
  }

  if (automated.isAiGenerated || (automated.riskLevel ?? '').toLowerCase() == 'high') {
    return MemberIntegrityBannerModel(
      heading: 'AI Detected',
      subtitle: 'Automated classification',
      detail: automated.detail.isNotEmpty
          ? automated.detail
          : 'Automated screening classified this upload as AI Detected under current policy.',
      colorKind: MemberIntegrityColorKind.red,
      iconKind: MemberIntegrityIconKind.ai,
      showPendingReviewFooter: false,
    );
  }

  if (automated.isSuspicious ||
      (automated.riskLevel ?? '').toLowerCase() == 'suspicious' ||
      MemberReviewStatus.isReviewPending(admin)) {
    return MemberIntegrityBannerModel(
      heading: 'Suspicious',
      subtitle: 'Review recommended',
      detail: automated.detail.isNotEmpty
          ? automated.detail
          : 'The automated analysis found signals that require review.',
      colorKind: MemberIntegrityColorKind.yellow,
      iconKind: MemberIntegrityIconKind.warning,
      showPendingReviewFooter: true,
      pendingReviewFooter: 'Officers may review this submission for authenticity.',
    );
  }

  final lowSubtitle = automated.isCameraProvenanceStrong ? 'Camera provenance verified' : '';
  return MemberIntegrityBannerModel(
    heading: 'No AI Detected',
    subtitle: lowSubtitle,
    detail: automated.detail.isNotEmpty
        ? automated.detail
        : 'Automated screening result: No AI Detected. This is not proof of origin.',
    colorKind: MemberIntegrityColorKind.green,
    iconKind: MemberIntegrityIconKind.verified,
  );
}

/// Compact evaluation report: verification title + one-line explanation.
class MemberReportVerificationStatus {
  const MemberReportVerificationStatus({
    required this.title,
    required this.explanation,
    required this.colorKind,
    required this.iconKind,
  });

  final String title;
  final String explanation;
  final MemberIntegrityColorKind colorKind;
  final MemberIntegrityIconKind iconKind;
}

MemberReportVerificationStatus memberReportVerificationStatus({
  required AiDetectionResult automated,
  String? adminReviewStatus,
  PhotoEvaluationResult? evaluationResult,
}) {
  if (automated.isDeferredAuthenticity) {
    return const MemberReportVerificationStatus(
      title: 'Processing',
      explanation: 'Authenticity screening is still running for this submission.',
      colorKind: MemberIntegrityColorKind.accent,
      iconKind: MemberIntegrityIconKind.pending,
    );
  }
  if (MemberReviewStatus.isReuploadRequested(adminReviewStatus)) {
    return const MemberReportVerificationStatus(
      title: 'Re-upload Required',
      explanation: 'An administrator needs a new file before this evaluation can continue.',
      colorKind: MemberIntegrityColorKind.accent,
      iconKind: MemberIntegrityIconKind.neutral,
    );
  }
  if (MemberReviewStatus.isAdminRejected(adminReviewStatus)) {
    return const MemberReportVerificationStatus(
      title: 'Rejected',
      explanation: 'An administrator completed review and did not approve this submission for scoring or XP.',
      colorKind: MemberIntegrityColorKind.red,
      iconKind: MemberIntegrityIconKind.ai,
    );
  }
  if (MemberReviewStatus.isAdminConfirmedAi(adminReviewStatus) ||
      automated.isAiGenerated ||
      (automated.riskLevel ?? '').toLowerCase() == 'high') {
    return const MemberReportVerificationStatus(
      title: 'AI Detected',
      explanation:
          'This upload is classified as AI Detected under current policy. '
          'Quality coaching and XP are not awarded for AI Detected submissions.',
      colorKind: MemberIntegrityColorKind.red,
      iconKind: MemberIntegrityIconKind.ai,
    );
  }
  if (MemberReviewStatus.isAdminConfirmedHuman(adminReviewStatus)) {
    return const MemberReportVerificationStatus(
      title: 'Verified as Human',
      explanation: 'An administrator verified this upload as human-captured.',
      colorKind: MemberIntegrityColorKind.green,
      iconKind: MemberIntegrityIconKind.verified,
    );
  }
  if (MemberReviewStatus.isAcceptedWithWarning(adminReviewStatus)) {
    return const MemberReportVerificationStatus(
      title: 'Verified as Human',
      explanation: 'Review completed and accepted with an admin warning on record.',
      colorKind: MemberIntegrityColorKind.yellow,
      iconKind: MemberIntegrityIconKind.warning,
    );
  }
  if (MemberReviewStatus.isAutomatedLowAiRisk(adminReviewStatus)) {
    return const MemberReportVerificationStatus(
      title: 'Verified',
      explanation: 'Auto-cleared under integrity policy. No administrator review was required.',
      colorKind: MemberIntegrityColorKind.green,
      iconKind: MemberIntegrityIconKind.verified,
    );
  }
  if (memberShowOverallMediaUnderReview(
    automated: automated,
    adminReviewStatus: adminReviewStatus,
  )) {
    if (memberProvenancePartialAndroidPendingReview(
      automated: automated,
      adminReviewStatus: adminReviewStatus,
    )) {
      return const MemberReportVerificationStatus(
        title: 'Requires Manual Review',
        explanation:
            'Low AI risk, but camera metadata is incomplete. This is not treated as AI-generated; an officer must still confirm the file.',
        colorKind: MemberIntegrityColorKind.yellow,
        iconKind: MemberIntegrityIconKind.pending,
      );
    }
    final aiTier = memberAutomatedAiRiskTierLabel(automated);
    if (aiTier == 'Suspicious') {
      return const MemberReportVerificationStatus(
        title: 'Requires Manual Review',
        explanation:
            'Suspicious screening signals require administrator review before scores and XP are final.',
        colorKind: MemberIntegrityColorKind.yellow,
        iconKind: MemberIntegrityIconKind.pending,
      );
    }
    return MemberReportVerificationStatus(
      title: 'Requires Manual Review',
      explanation: evaluationResult != null
          ? 'Scores and XP stay pending until an administrator completes verification.'
          : 'Administrative verification is required before this submission is finalized.',
      colorKind: MemberIntegrityColorKind.yellow,
      iconKind: MemberIntegrityIconKind.pending,
    );
  }
  if (automated.isAiAnalysisUnavailable) {
    return const MemberReportVerificationStatus(
      title: 'Requires Manual Review',
      explanation: 'AI authenticity screening did not complete; administrator review is required.',
      colorKind: MemberIntegrityColorKind.yellow,
      iconKind: MemberIntegrityIconKind.warning,
    );
  }
  return const MemberReportVerificationStatus(
    title: 'Verified',
    explanation: 'No administrator review is required for this submission.',
    colorKind: MemberIntegrityColorKind.green,
    iconKind: MemberIntegrityIconKind.verified,
  );
}

String memberCompactProvenanceStatusLabel(AiDetectionResult automated) {
  if (automated.isCameraProvenanceStrong) return 'Strong';
  if (automated.isCameraProvenancePartial) return 'Partial';
  return 'Unavailable';
}

String memberCompactProvenanceBrief(
  AiDetectionResult automated, {
  String? adminReviewStatus,
}) {
  if (automated.isCameraProvenanceStrong) {
    return 'Camera or container metadata supports the reported capture source.';
  }
  if (automated.isCameraProvenancePartial) {
    return memberAiDetectionIsVideoContainerProvenance(automated)
        ? 'Some recording metadata is present; missing make/model is not proof of AI generation.'
        : 'Some camera metadata is present; incomplete tags are not proof of AI generation.';
  }
  return 'Reliable in-camera provenance was not found. This alone is not proof of AI generation.';
}

/// Compact XP line for evaluation report (never treats preview as awarded XP).
class MemberReportXpStatus {
  const MemberReportXpStatus({
    required this.headline,
    required this.detail,
    required this.colorKind,
  });

  final String headline;
  final String detail;
  final MemberIntegrityColorKind colorKind;
}

MemberReportXpStatus memberReportXpStatus(
  PhotoEvaluationResult result, {
  String? adminReviewStatus,
}) {
  if (MemberReviewStatus.isAdminRejected(adminReviewStatus) ||
      MemberReviewStatus.isAdminConfirmedAi(adminReviewStatus)) {
    return const MemberReportXpStatus(
      headline: 'Not awarded',
      detail: 'XP was not granted for this submission after administrator review.',
      colorKind: MemberIntegrityColorKind.red,
    );
  }
  if (MemberReviewStatus.isReuploadRequested(adminReviewStatus)) {
    return const MemberReportXpStatus(
      headline: 'Not awarded',
      detail: 'Upload a replacement file to continue. XP is not applied until review succeeds.',
      colorKind: MemberIntegrityColorKind.accent,
    );
  }
  if (result.xpAlreadyAwardedEffective) {
    final awarded = result.memberXpAwardedPoints ?? 0;
    if (awarded > 0) {
      return MemberReportXpStatus(
        headline: '$awarded XP awarded',
        detail: 'XP already awarded for this submission.',
        colorKind: MemberIntegrityColorKind.green,
      );
    }
    return const MemberReportXpStatus(
      headline: 'Already awarded',
      detail: 'XP already awarded for this submission.',
      colorKind: MemberIntegrityColorKind.green,
    );
  }
  final awarded = result.memberXpAwardedPoints;
  if (awarded != null && awarded > 0) {
    return MemberReportXpStatus(
      headline: '$awarded XP awarded',
      detail: 'Rewards were released after verification and scoring.',
      colorKind: MemberIntegrityColorKind.green,
    );
  }
  if (awarded == 0 && result.memberScoresReleasedEffective && !result.xpPendingEffective) {
    return const MemberReportXpStatus(
      headline: 'Not awarded',
      detail: 'Scores may be visible, but XP was not granted for this submission.',
      colorKind: MemberIntegrityColorKind.neutral,
    );
  }
  if (result.xpPendingEffective || result.scoresHeldForReview) {
    return const MemberReportXpStatus(
      headline: 'Pending',
      detail: 'XP pending.',
      colorKind: MemberIntegrityColorKind.yellow,
    );
  }
  if (result.xpEligibleEffective == false) {
    return const MemberReportXpStatus(
      headline: 'Not awarded',
      detail: 'This submission is not eligible for XP under the current integrity outcome.',
      colorKind: MemberIntegrityColorKind.neutral,
    );
  }
  return const MemberReportXpStatus(
    headline: 'Pending',
    detail: 'XP pending.',
    colorKind: MemberIntegrityColorKind.yellow,
  );
}

/// One-line XP outcome for the member saved evaluation report.
String memberReportReviewDecisionXpLine(
  PhotoEvaluationResult result, {
  String? adminReviewStatus,
}) {
  if (MemberReviewStatus.isAdminRejected(adminReviewStatus) ||
      MemberReviewStatus.isAdminConfirmedAi(adminReviewStatus)) {
    return 'XP not awarded for this submission.';
  }
  if (MemberReviewStatus.isReuploadRequested(adminReviewStatus)) {
    return 'XP not awarded until a replacement upload is approved.';
  }
  if (result.xpAlreadyAwardedEffective) {
    final awarded = result.memberXpAwardedPoints ?? 0;
    if (awarded > 0) {
      return '$awarded XP already awarded for this submission.';
    }
    return 'XP already awarded for this submission.';
  }
  final awarded = result.memberXpAwardedPoints;
  if (awarded != null && awarded > 0) {
    return '$awarded XP awarded for this submission.';
  }
  if (awarded == 0 &&
      result.memberScoresReleasedEffective &&
      !result.xpPendingEffective) {
    return 'XP not awarded for this submission.';
  }
  if (result.xpPendingEffective || result.scoresHeldForReview) {
    if (result.xpPointsPreviewEffective > 0) {
      return 'XP pending. Up to ${result.xpPointsPreviewEffective} XP if approved after review.';
    }
    return 'XP pending.';
  }
  if (result.xpEligibleEffective == false) {
    return 'XP not awarded for this submission.';
  }
  return 'XP pending.';
}

/// Saved evaluation report: single authoritative admin / XP summary for members.
class MemberReportReviewDecision {
  const MemberReportReviewDecision({
    required this.statusTitle,
    required this.reason,
    required this.xpOutcomeLine,
    required this.colorKind,
    required this.iconKind,
    this.administratorRemarks,
  });

  final String statusTitle;
  final String reason;
  final String? administratorRemarks;
  final String xpOutcomeLine;
  final MemberIntegrityColorKind colorKind;
  final MemberIntegrityIconKind iconKind;
}

String? _dedupeAdministratorRemarks({
  required String? adminRemarks,
  required String reason,
}) {
  final remarks = adminRemarks?.trim() ?? '';
  if (remarks.isEmpty) return null;
  final reasonLower = reason.trim().toLowerCase();
  if (reasonLower.isEmpty) return remarks;
  final r = remarks.toLowerCase();
  if (r == reasonLower) return null;
  if (reasonLower.contains(r) || r.contains(reasonLower)) return null;
  return remarks;
}

MemberReportReviewDecision memberEvaluationReportReviewDecision({
  required PhotoEvaluationResult result,
  String? adminReviewStatus,
  String? adminRemarks,
}) {
  final xpLine = memberReportReviewDecisionXpLine(
    result,
    adminReviewStatus: adminReviewStatus,
  );
  final automated = result.aiDetection;
  final remarksForCard = _dedupeAdministratorRemarks(
    adminRemarks: adminRemarks,
    reason: '',
  );

  if (MemberReviewStatus.isAdminConfirmedAi(adminReviewStatus)) {
    const reason =
        'This upload is classified as AI Detected under current policy. '
        'Quality coaching and XP are not awarded for AI Detected submissions.';
    return MemberReportReviewDecision(
      statusTitle: 'AI Detected',
      reason: reason,
      administratorRemarks: _dedupeAdministratorRemarks(
        adminRemarks: adminRemarks,
        reason: reason,
      ),
      xpOutcomeLine: xpLine,
      colorKind: MemberIntegrityColorKind.red,
      iconKind: MemberIntegrityIconKind.ai,
    );
  }

  if (MemberReviewStatus.isAdminRejected(adminReviewStatus)) {
    const fallbackReason =
        'An administrator completed review and did not approve this submission.';
    final remarks = adminRemarks?.trim() ?? '';
    final reason = remarks.isNotEmpty ? remarks : fallbackReason;
    return MemberReportReviewDecision(
      statusTitle: 'Submission Rejected',
      reason: reason,
      administratorRemarks: _dedupeAdministratorRemarks(
        adminRemarks: adminRemarks,
        reason: reason,
      ),
      xpOutcomeLine: xpLine,
      colorKind: MemberIntegrityColorKind.red,
      iconKind: MemberIntegrityIconKind.warning,
    );
  }

  if (MemberReviewStatus.isReuploadRequested(adminReviewStatus)) {
    const fallback =
        'An administrator requested a new upload before this evaluation can continue.';
    final remarks = adminRemarks?.trim() ?? '';
    final reason = remarks.isNotEmpty ? remarks : fallback;
    return MemberReportReviewDecision(
      statusTitle: 'Re-upload Required',
      reason: reason,
      administratorRemarks: _dedupeAdministratorRemarks(
        adminRemarks: adminRemarks,
        reason: reason,
      ),
      xpOutcomeLine: xpLine,
      colorKind: MemberIntegrityColorKind.accent,
      iconKind: MemberIntegrityIconKind.neutral,
    );
  }

  if (MemberReviewStatus.isAdminConfirmedHuman(adminReviewStatus)) {
    const reason = 'An administrator verified this upload as human-captured.';
    return MemberReportReviewDecision(
      statusTitle: 'Approved',
      reason: reason,
      administratorRemarks: _dedupeAdministratorRemarks(
        adminRemarks: adminRemarks,
        reason: reason,
      ),
      xpOutcomeLine: xpLine,
      colorKind: MemberIntegrityColorKind.green,
      iconKind: MemberIntegrityIconKind.verified,
    );
  }

  if (MemberReviewStatus.isAcceptedWithWarning(adminReviewStatus)) {
    const reason =
        'An administrator accepted this submission and recorded a warning on file.';
    return MemberReportReviewDecision(
      statusTitle: 'Approved with Warning',
      reason: reason,
      administratorRemarks: _dedupeAdministratorRemarks(
        adminRemarks: adminRemarks,
        reason: reason,
      ),
      xpOutcomeLine: xpLine,
      colorKind: MemberIntegrityColorKind.yellow,
      iconKind: MemberIntegrityIconKind.warning,
    );
  }

  if (MemberReviewStatus.isAutomatedLowAiRisk(adminReviewStatus)) {
    const reason =
        'Automated screening cleared this upload. No administrator review was required.';
    return MemberReportReviewDecision(
      statusTitle: 'Approved',
      reason: reason,
      administratorRemarks: remarksForCard,
      xpOutcomeLine: xpLine,
      colorKind: MemberIntegrityColorKind.green,
      iconKind: MemberIntegrityIconKind.verified,
    );
  }

  if (automated.isDeferredAuthenticity) {
    return MemberReportReviewDecision(
      statusTitle: 'Processing',
      reason: 'Authenticity screening is still running for this submission.',
      administratorRemarks: remarksForCard,
      xpOutcomeLine: xpLine,
      colorKind: MemberIntegrityColorKind.accent,
      iconKind: MemberIntegrityIconKind.pending,
    );
  }

  if (MemberReviewStatus.isFinalAdminDecision(adminReviewStatus)) {
    final normalized = MemberReviewStatus.normalize(adminReviewStatus);
    return MemberReportReviewDecision(
      statusTitle: 'Review Complete',
      reason:
          'Administrator review status: ${normalized.replaceAll('_', ' ')}.',
      administratorRemarks: remarksForCard,
      xpOutcomeLine: xpLine,
      colorKind: MemberIntegrityColorKind.neutral,
      iconKind: MemberIntegrityIconKind.neutral,
    );
  }

  if (memberShowOverallMediaUnderReview(
    automated: automated,
    adminReviewStatus: adminReviewStatus,
  )) {
    String reason;
    if (memberProvenancePartialAndroidPendingReview(
      automated: automated,
      adminReviewStatus: adminReviewStatus,
    )) {
      reason =
          'Screening found no major AI concerns, but an officer must still confirm this file. '
          'Incomplete camera metadata alone does not mean the media is fake.';
    } else {
      final aiTier = memberAutomatedAiRiskTierLabel(automated);
      if (aiTier == 'Suspicious') {
        reason =
            'Screening flagged this upload for a closer look. Scores and XP stay pending until review completes.';
      } else {
        reason =
            'An administrator must complete review before this submission is finalized.';
      }
    }
    return MemberReportReviewDecision(
      statusTitle: 'Requires Manual Review',
      reason: reason,
      administratorRemarks: remarksForCard,
      xpOutcomeLine: xpLine,
      colorKind: MemberIntegrityColorKind.yellow,
      iconKind: MemberIntegrityIconKind.pending,
    );
  }

  if (automated.isAiAnalysisUnavailable) {
    return MemberReportReviewDecision(
      statusTitle: 'Requires Manual Review',
      reason:
          'Automated screening could not finish. An administrator must review this submission.',
      administratorRemarks: remarksForCard,
      xpOutcomeLine: xpLine,
      colorKind: MemberIntegrityColorKind.yellow,
      iconKind: MemberIntegrityIconKind.warning,
    );
  }

  if (automated.isAiGenerated ||
      MemberReviewStatus.isAdminConfirmedAi(adminReviewStatus) ||
      (automated.riskLevel ?? '').toLowerCase() == 'high') {
    return MemberReportReviewDecision(
      statusTitle: 'AI Detected',
      reason:
          'Automated screening classified this upload as AI Detected under current policy. '
          'Quality coaching and XP are not awarded for AI Detected submissions.',
      administratorRemarks: remarksForCard,
      xpOutcomeLine: xpLine,
      colorKind: MemberIntegrityColorKind.red,
      iconKind: MemberIntegrityIconKind.ai,
    );
  }

  return MemberReportReviewDecision(
    statusTitle: 'Approved',
    reason: 'No administrator review is required for this submission.',
    administratorRemarks: remarksForCard,
    xpOutcomeLine: xpLine,
    colorKind: MemberIntegrityColorKind.green,
    iconKind: MemberIntegrityIconKind.verified,
  );
}

/// Plain-English media integrity status on the member Evaluation Result screen.
class MemberMediaCheckPresentation {
  const MemberMediaCheckPresentation({
    required this.statusLabel,
    required this.summary,
    this.detail,
    required this.colorKind,
    required this.iconKind,
  });

  final String statusLabel;
  final String summary;
  final String? detail;
  final MemberIntegrityColorKind colorKind;
  final MemberIntegrityIconKind iconKind;
}

MemberMediaCheckPresentation memberEvaluationResultMediaCheck({
  required AiDetectionResult automated,
  String? adminReviewStatus,
  PhotoEvaluationResult? evaluationResult,
}) {
  if (MemberReviewStatus.isReuploadRequested(adminReviewStatus)) {
    return MemberMediaCheckPresentation(
      statusLabel: 'Reupload Required',
      summary: 'An administrator needs a new photo or video before this evaluation can continue.',
      detail: evaluationResult?.reviewGateMessage?.trim().isNotEmpty == true
          ? evaluationResult!.reviewGateMessage!.trim()
          : null,
      colorKind: MemberIntegrityColorKind.accent,
      iconKind: MemberIntegrityIconKind.neutral,
    );
  }

  if (MemberReviewStatus.isAdminRejected(adminReviewStatus)) {
    return MemberMediaCheckPresentation(
      statusLabel: 'Rejected',
      summary:
          'An administrator completed review and did not approve this submission.',
      detail: _memberMediaCheckGateDetail(evaluationResult),
      colorKind: MemberIntegrityColorKind.red,
      iconKind: MemberIntegrityIconKind.ai,
    );
  }

  if (MemberReviewStatus.isAdminConfirmedAi(adminReviewStatus) ||
      (automated.isAiGenerated &&
          !MemberReviewStatus.isAdminConfirmedHuman(adminReviewStatus) &&
          !MemberReviewStatus.isAcceptedWithWarning(adminReviewStatus)) ||
      (automated.riskLevel ?? '').toLowerCase() == 'high') {
    return MemberMediaCheckPresentation(
      statusLabel: 'AI Detected',
      summary:
          'Automated screening classified this upload as AI Detected. '
          'Quality coaching and XP are not awarded for AI Detected submissions.',
      detail: _memberMediaCheckGateDetail(evaluationResult),
      colorKind: MemberIntegrityColorKind.red,
      iconKind: MemberIntegrityIconKind.ai,
    );
  }

  if (automated.isDeferredAuthenticity) {
    return const MemberMediaCheckPresentation(
      statusLabel: 'Under Review',
      summary: 'Your file is still being checked. Results may update when screening finishes.',
      colorKind: MemberIntegrityColorKind.accent,
      iconKind: MemberIntegrityIconKind.pending,
    );
  }

  if (memberShowOverallMediaUnderReview(
    automated: automated,
    adminReviewStatus: adminReviewStatus,
  )) {
    final aiTier = memberAutomatedAiRiskTierLabel(automated);
    String summary;
    if (memberProvenancePartialAndroidPendingReview(
      automated: automated,
      adminReviewStatus: adminReviewStatus,
    )) {
      summary =
          'Screening found no major AI concerns, but an officer still needs to confirm this file. '
          'Missing camera details alone do not mean the media is fake.';
    } else if (aiTier == 'Suspicious') {
      summary =
          'Screening flagged this upload for a closer look. Scores and XP stay pending until review completes.';
    } else {
      summary =
          'An officer is reviewing this upload. Scores, coaching, and XP may stay pending until review finishes.';
    }
    return MemberMediaCheckPresentation(
      statusLabel: 'Requires Manual Review',
      summary: summary,
      detail: _memberMediaCheckGateDetail(evaluationResult),
      colorKind: MemberIntegrityColorKind.yellow,
      iconKind: MemberIntegrityIconKind.pending,
    );
  }

  if (automated.isAiAnalysisUnavailable) {
    return MemberMediaCheckPresentation(
      statusLabel: 'Requires Manual Review',
      summary:
          'Automated screening could not finish. An officer review is required before this submission is finalized.',
      detail: _memberMediaCheckGateDetail(evaluationResult),
      colorKind: MemberIntegrityColorKind.yellow,
      iconKind: MemberIntegrityIconKind.warning,
    );
  }

  if (MemberReviewStatus.isAdminConfirmedHuman(adminReviewStatus)) {
    return const MemberMediaCheckPresentation(
      statusLabel: 'No AI Detected',
      summary:
          'An officer verified this upload after review. '
          'Automated checks cannot prove a photo or video is authentic.',
      colorKind: MemberIntegrityColorKind.green,
      iconKind: MemberIntegrityIconKind.verified,
    );
  }

  if (MemberReviewStatus.isAcceptedWithWarning(adminReviewStatus)) {
    return const MemberMediaCheckPresentation(
      statusLabel: 'No AI Detected',
      summary:
          'Review completed and your upload was accepted with an admin note on record.',
      colorKind: MemberIntegrityColorKind.yellow,
      iconKind: MemberIntegrityIconKind.warning,
    );
  }

  if (MemberReviewStatus.isAutomatedLowAiRisk(adminReviewStatus)) {
    return const MemberMediaCheckPresentation(
      statusLabel: 'No AI Detected',
      summary:
          'Automated screening result: No AI Detected. '
          'Automated checks look for common signs of edited or AI-generated media; they cannot prove authenticity.',
      colorKind: MemberIntegrityColorKind.green,
      iconKind: MemberIntegrityIconKind.verified,
    );
  }

  final aiTier = memberAutomatedAiRiskTierLabel(automated);
  if (aiTier == 'AI Detected' ||
      (automated.riskLevel ?? '').toLowerCase() == 'high') {
    return MemberMediaCheckPresentation(
      statusLabel: 'AI Detected',
      summary:
          'Automated screening classified this upload as AI Detected. '
          'Quality coaching and XP are not awarded for AI Detected submissions.',
      detail: _memberMediaCheckGateDetail(evaluationResult),
      colorKind: MemberIntegrityColorKind.red,
      iconKind: MemberIntegrityIconKind.ai,
    );
  }
  if (aiTier == 'Suspicious') {
    return MemberMediaCheckPresentation(
      statusLabel: 'Requires Manual Review',
      summary:
          'Screening flagged this upload for a closer look. Scores and XP stay pending until review completes.',
      detail: _memberMediaCheckGateDetail(evaluationResult),
      colorKind: MemberIntegrityColorKind.yellow,
      iconKind: MemberIntegrityIconKind.warning,
    );
  }

  return const MemberMediaCheckPresentation(
    statusLabel: 'No AI Detected',
    summary:
        'Automated screening result: No AI Detected. '
        'Automated checks look for common signs of edited or AI-generated media; they cannot prove authenticity.',
    colorKind: MemberIntegrityColorKind.green,
    iconKind: MemberIntegrityIconKind.verified,
  );
}

String? _memberMediaCheckGateDetail(PhotoEvaluationResult? evaluationResult) {
  if (evaluationResult == null) return null;
  final gate = evaluationResult.reviewGateMessage?.trim() ?? '';
  if (gate.isNotEmpty) return gate;
  if (evaluationResult.scoresHeldForReview) {
    return 'Quality scores and coaching stay hidden until review completes.';
  }
  if (evaluationResult.xpPendingEffective && evaluationResult.xpPointsPreviewEffective > 0) {
    return 'Up to ${evaluationResult.xpPointsPreviewEffective} XP may be awarded after review if approved.';
  }
  return null;
}

Color memberIntegrityColorKindToColor(MemberIntegrityColorKind kind) => switch (kind) {
      MemberIntegrityColorKind.green => kGreen,
      MemberIntegrityColorKind.yellow => kYellow,
      MemberIntegrityColorKind.red => kRed,
      MemberIntegrityColorKind.accent => kAccent,
      MemberIntegrityColorKind.neutral => kTextSecondary,
    };

/// Adjust frozen criteria_json flags when admin review has completed.
PhotoEvaluationResult applyAdminReviewToPhotoResult(
  PhotoEvaluationResult result,
  String? adminReviewStatus,
) {
  if (MemberReviewStatus.isAutomatedLowAiRisk(adminReviewStatus)) {
    return result.copyWithIntegrity(
      qualityProvisional: false,
      xpPending: false,
      xpEligible: true,
      showQualityFeedback: true,
      memberScoresReleased: true,
      reviewGateMessage: '',
      memberIntegrityMessage: '',
    );
  }
  if (!MemberReviewStatus.isFinalAdminDecision(adminReviewStatus)) return result;
  if (MemberReviewStatus.isAdminConfirmedHuman(adminReviewStatus)) {
    return result.copyWithIntegrity(
      qualityProvisional: false,
      xpPending: false,
      xpEligible: true,
      showQualityFeedback: true,
      memberScoresReleased: true,
      reviewGateMessage: null,
    );
  }
  if (MemberReviewStatus.isAdminConfirmedAi(adminReviewStatus) ||
      MemberReviewStatus.isAdminRejected(adminReviewStatus)) {
    return result.copyWithIntegrity(
      qualityProvisional: false,
      xpPending: true,
      xpEligible: false,
      showQualityFeedback: false,
      memberScoresReleased: false,
    );
  }
  if (MemberReviewStatus.isReuploadRequested(adminReviewStatus)) {
    return result.copyWithIntegrity(
      showQualityFeedback: false,
      memberScoresReleased: false,
      xpPending: true,
      xpEligible: false,
    );
  }
  if (MemberReviewStatus.isAcceptedWithWarning(adminReviewStatus)) {
    return result.copyWithIntegrity(
      qualityProvisional: false,
      xpPending: false,
      xpEligible: true,
      showQualityFeedback: true,
    );
  }
  return result;
}
