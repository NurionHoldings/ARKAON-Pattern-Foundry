# ARKAON AI Image Studio — implementation contract
Status: DEVELOPMENT / PRODUCT_IMPLEMENT_HOLD. No paid calls or production deployment authorized.
## Stages and acceptance
2. Analyze decoded pixels locally: luminance, contrast, saturation, clipping; recommendations must cite measured values.
3. Natural-language intent -> validated operations; ambiguous or unsupported commands require clarification. Generative provider disabled until configured and approved.
4. Produce three actual preview artifacts with distinct parameters; label deterministic edits separately from generated content.
5. Mask-based selection, undo, preserve pixels outside mask; semantic removal requires approved provider.
6. Versioned project history, explicit candidate selection, original immutable; no silent overwrite.
7. Export PNG and explicit document insertion; website publishing requires separate approval.
8. Opt-in preference store, editable/resettable, no model-training claim; isolate users and prohibit cross-user retrieval.
## Gates
Provider credentials server-side only; consent before external transfer, copyright declaration, cost ceiling default zero, authenticated tenant isolation, file validation, retention/deletion, audit trace, idempotency, provider timeout. No fabricated images or successful job states. Browser tests for each stage; independent audit and operator approval before merge.
