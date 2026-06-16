# **Product Requirements Document (PRD) — Phase 1**

**Product:** AI Educational Content Generation Service
**Scope:** Automated generation of structured teaching modules (LO → Lesson Plan → Slides + MCQ + Quiz → Packaged Deck)
**Audience:** Engineering curriculum (initial focus: Mechanical Engineering, 2nd year level)

---

## **1. Objective**

Build a **cost-efficient, reliable AI service** that converts a structured topic outline into a **fully packaged, interactive teaching module**, with:

* Strong pedagogical structure
* Strict JSON outputs (machine-consumable)
* Minimal human intervention
* Built-in validation and retry mechanisms

---

## **2. Success Criteria**

### Functional

* Generate complete module from input topic
* Maintain **strict schema compliance (≥ 95%)**
* Ensure **LO → content alignment**

### Quality

* ≥ 80% outputs pass validation without 5.3 escalation
* ≥ 70% MCQs meet quality standards (clear, non-trivial distractors)

### Cost

* Target: **≤ $0.15 per topic (avg)**

### Latency

* ≤ 20–30 seconds per module (async acceptable)

---

## **3. Input Specification**

### Required Input

```json
{
  "topic": "Second Law of Thermodynamics",
  "subtopics": [
    "Kelvin-Planck Statement",
    "Clausius Statement",
    "Entropy",
    "Irreversibility",
    "Heat Engines"
  ],
  "target_audience": "2nd year Mechanical Engineering"
}
```

### Optional Input

* Lecture notes (PDF/text)
* Reference material
* Difficulty level override

---

## **4. Output Specification**

### Final Output: `Interactive Deck JSON`

```json
{
  "learning_objectives": [...],
  "lesson_plan": [...],
  "slides": [...],
  "mcqs": [...],
  "quiz": [...],
  "metadata": {
    "topic": "...",
    "estimated_duration": "...",
    "difficulty": "..."
  }
}
```

---

## **5. Pipeline Overview**

```text
Input 
 → LO + Lesson Plan (5.2)
 → Validator Layer
 → Slides Generation (5.2)
 → Validator Layer
 → MCQ + Quiz Generation (5.2)
 → Validator Layer
 → Packager (code / mini)
 → Output JSON
```

---

## **6. Functional Components**

### **6.1 Learning Objectives + Lesson Plan Generator**

**Model:** GPT-5.2
**Input:** topic + subtopics
**Output:**

```json
{
  "learning_objectives": [
    {
      "id": "LO1",
      "text": "...",
      "taxonomy_level": "understand"
    }
  ],
  "lesson_plan": [
    {
      "section": "...",
      "linked_los": ["LO1"],
      "duration_min": 10
    }
  ]
}
```

---

### **6.2 Slides Generator**

**Model:** GPT-5.2
**Input:** LO + lesson plan

**Output:**

```json
{
  "slides": [
    {
      "slide_id": "S1",
      "title": "...",
      "content": ["bullet1", "bullet2"],
      "linked_lo": "LO1",
      "diagram_hint": "optional"
    }
  ]
}
```

---

### **6.3 MCQ Generator**

**Model:** GPT-5.2
**Input:** LO + slides

**Output:**

```json
{
  "mcqs": [
    {
      "question": "...",
      "options": ["A", "B", "C", "D"],
      "correct_option": "B",
      "explanation": "...",
      "linked_lo": "LO1",
      "difficulty": "medium"
    }
  ]
}
```

---

### **6.4 Quiz Generator**

**Model:** GPT-5.2

**Output:**

* 5–8 short assessment questions
* Mixed difficulty

---

### **6.5 Packager**

**Implementation:** Code (preferred) or GPT-5.1-mini

**Responsibilities:**

* Merge all components
* Ensure schema consistency
* Add metadata
* Output final JSON

---

## **7. Validation System (Critical Component)**

### **7.1 Tiered Validation Architecture**

---

### **Level 1 — Rule-Based Validator (Mandatory)**

Checks:

* JSON validity
* Required fields present
* LO count (4–8)
* Slide-to-LO mapping
* MCQ completeness

---

### **Level 2 — LLM Validator (GPT-5.1-mini or GPT-5.2)**

Checks:

* Conceptual clarity
* Redundancy
* Coverage gaps

Output:

```json
{
  "needs_revision": true,
  "severity": "low | medium | high",
  "issues": [...]
}
```

---

### **Level 3 — GPT-5.3 Validator (Escalation Only)**

Triggered only when:

* Severity = high
* Critical conceptual error detected

---

### **7.2 Retry Strategy**

* Max retries: 2 per stage
* Use validator feedback for targeted regeneration
* Avoid full pipeline restart

---

## **8. Error Handling**

| Scenario         | Action                      |
| ---------------- | --------------------------- |
| Invalid JSON     | Retry → Repair model        |
| Missing fields   | Regenerate specific section |
| Conceptual error | Escalate to GPT-5.3         |
| Repeated failure | Mark as failed + log        |

---

## **9. Cost Optimization Strategy**

* Default model: GPT-5.2
* GPT-5.3 used only for:

  * high-severity validation
  * fallback generation

### Techniques:

* Caching (topic-level)
* Partial regeneration (not full pipeline)
* Chunked slide generation (optional)

---

## **10. Non-Functional Requirements**

### Performance

* Async processing supported
* Queue-based execution (Celery / BullMQ)

### Scalability

* Modular pipeline (each stage isolated)
* Stateless services

### Reliability

* ≥ 95% successful runs without manual intervention

---

## **11. API Design (Phase 1)**

### **POST /generate-module**

**Request:**

```json
{
  "topic": "...",
  "subtopics": [...],
  "target_audience": "..."
}
```

**Response:**

```json
{
  "job_id": "...",
  "status": "processing"
}
```

---

### **GET /status/{job_id}**

Returns:

* progress
* final output (if complete)

---

## **12. Logging & Observability**

Track:

* token usage per stage
* model usage
* validation failures
* retry counts

---

## **13. Out of Scope (Phase 2)**

* Human feedback loop
* RAG-based improvement
* Diagram generation engine
* Adaptive quizzes
* Personalization

---

## **14. Future Extensions (Phase 2 Preview)**

* Teacher edits ingestion
* RAG-based learning
* Rule extraction from feedback
* Diagram service integration

---

## **Final Summary**

Phase 1 delivers:

* A **deterministic, structured content pipeline**
* Controlled cost (~$0.10–0.15 per topic)
* High reliability via **tiered validation**
* Clean separation of:

  * generation
  * validation
  * packaging

