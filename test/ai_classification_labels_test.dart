import 'package:flutter_test/flutter_test.dart';

import 'package:access_mobile/shared/models/photo_evaluation_result.dart';
import 'package:access_mobile/shared/utils/member_integrity_display.dart';

void main() {
  group('member AI classification labels', () {
    test('high AI score / ai_generated → AI Detected, not Pending Verification', () {
      const ai = AiDetectionResult(
        verdict: 'ai_generated',
        confidence: 0.82,
        probability: 0.82,
        riskLevel: 'high',
        visualRiskLevel: 'high',
        requiresReviewFlag: true,
        isFinal: true,
        detail: 'High detector signal.',
      );

      expect(memberAutomatedAiRiskTierLabel(ai), 'AI Detected');
      expect(
        memberShowOverallMediaUnderReview(
          automated: ai,
          adminReviewStatus: 'pending_review',
        ),
        isFalse,
      );
      expect(
        memberSubmissionWorkflowStatusLabel(
          automated: ai,
          adminReviewStatus: 'confirmed_ai_generated',
        ),
        'AI Detected',
      );
      expect(
        memberSeparatedIntegrityStatus(
          automated: ai,
          adminReviewStatus: 'pending_review',
        ).adminVerificationLabel,
        'Not required',
      );
      expect(memberFacingAiScoreLine(ai), isNull);
    });

    test('suspicious → Suspicious / Requires Manual Review', () {
      const ai = AiDetectionResult(
        verdict: 'suspicious',
        confidence: 0.55,
        probability: 0.42,
        riskLevel: 'suspicious',
        visualRiskLevel: 'suspicious',
        requiresReviewFlag: true,
        isFinal: true,
        detail: 'Inconclusive signals.',
      );

      expect(memberAutomatedAiRiskTierLabel(ai), 'Suspicious');
      expect(
        memberShowOverallMediaUnderReview(
          automated: ai,
          adminReviewStatus: 'needs_further_review',
        ),
        isTrue,
      );
      expect(
        memberSubmissionWorkflowStatusLabel(
          automated: ai,
          adminReviewStatus: 'needs_further_review',
        ),
        'Requires Manual Review',
      );
      expect(
        memberSeparatedIntegrityStatus(
          automated: ai,
          adminReviewStatus: 'needs_further_review',
        ).adminVerificationLabel,
        'Requires Manual Review',
      );
    });

    test('low AI score / human → No AI Detected', () {
      const ai = AiDetectionResult(
        verdict: 'authentic',
        confidence: 0.95,
        probability: 0.08,
        riskLevel: 'low',
        visualRiskLevel: 'low',
        requiresReviewFlag: false,
        provenancePolicyOutcome: 'low_ai_risk',
        cameraProvenanceStrength: 'strong',
        isFinal: true,
        detail: 'Low detector signal.',
      );

      expect(memberAutomatedAiRiskTierLabel(ai), 'No AI Detected');
      expect(
        memberShowOverallMediaUnderReview(
          automated: ai,
          adminReviewStatus: 'automated_low_ai_risk',
        ),
        isFalse,
      );
      expect(
        memberSubmissionWorkflowStatusLabel(
          automated: ai,
          adminReviewStatus: 'automated_low_ai_risk',
        ),
        'No AI Detected',
      );
      expect(memberFacingAiScoreLine(ai), isNull);
    });
  });
}
