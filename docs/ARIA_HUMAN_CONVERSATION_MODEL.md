# ARIA Human Conversation Intelligence Architecture Mapping

**Document Version:** 1.0  
**Generated:** September 14, 2026  
**Objective:** Transform ARIA from a reactive AI response engine into a context-aware personal conversational agent reflecting Morice's authentic voice, relationships, open threads, and personal taste.

---

## 1. System Capability Audit (EXISTS / PARTIAL / MISSING / BROKEN)

| Area | Status | Current Implementation | Target Human Intelligence Function |
| :--- | :---: | :--- | :--- |
| **WhatsApp Messaging Pipeline** | `EXISTS` | Baileys Observer (`index.js`), Sender (`sender.js`), FastAPI Ingest & Outbound queue, retry with backoff. | Seamless ingress/egress preserved. |
| **Risk & Autonomy Gates** | `EXISTS` | `decision.py` 9-signal engine (risk, mode, trust, actions, boundaries). | Safety foundation preserved: critical risk, financial, and unauthorized actions fail closed. |
| **Language & Code-Switching** | `PARTIAL` | `code_switch.py`, `train_personality.py` exemplars. Handles basic Sheng/Swahili mixing. | Dynamic Swahili/English code-switching reflecting contact and topic without artificial translation. |
| **Tone Detection** | `PARTIAL` | `tone_machine.py` with ToneStateMachine (playful, formal, neutral, urgent, etc.). | Contextual tone shift detection influencing decision to reply, joke, or stay silent. |
| **Conversational Opportunity Engine** | `MISSING` | Inbound messages currently only evaluate `needs_reply` as a boolean from the LLM classifier. | **New:** `OpportunityEngine` evaluating 7 actions: `REPLY`, `REACT`, `ASK`, `FOLLOW_UP`, `INTRODUCE_TOPIC`, `WAIT`, `SILENCE`. |
| **Anti-AI Linguistic Validator** | `MISSING` | None (only sentence count length checks in `scoring.py`). | **New:** Linguistic detector for AI idioms ("Certainly", "I'd be happy to", formal closings, generic apologies) with automatic rewrite. |
| **Humanness Scoring & Regeneration** | `MISSING` | None. | **New:** Multidimensional humanness score (style similarity, brevity, naturalness, AI-penalty). Triggers regeneration if score < threshold. |
| **Conversation State & Momentum** | `MISSING` | Messages evaluated turn-by-turn with 8-message history window; no persistent state machine. | **New:** `ConversationState` tracking active topic, momentum (`STARTING`, `ACTIVE`, `ENGAGING`, `CALM`, `ENDING`, `DORMANT`, `REOPENED`), turn count, and silence naturalness. |
| **Open Conversation Loops** | `MISSING` | None. Once a message is answered, the thread is considered closed. | **New:** `OpenConversationLoop` tracking promises, exams, job interviews, plans, and follow-up opportunities. |
| **Topic Memory Graph & Taste Model** | `PARTIAL` | Generic `memory_items` table (facts, notes). Insights extracted into generic chunks. | **New:** Structured `TopicMemory` and `PersonalTaste` tracking Morice's observable passions (Finance, Coding, Book-Ed, XAUUSD, food, music) with evidence weighting. |
| **Response Length & Fragmentation** | `PARTIAL` | Basic `message_sequencer.py` splits long text into chunks. | **New:** Predictive response length (single word, short phrase, single sentence, multi-message bursts, lowercase styling). |
| **Shadow Mode & Regression Benchmark** | `PARTIAL` | Static test suite (`benchmark.py`). | **New:** Real-time shadow mode comparison against Morice's personal replies and multi-turn regression benchmark. |
| **Personality Versioning & Feedback** | `MISSING` | Static `style_patterns`. | **New:** Profile versioning (v1, v2) with structured natural feedback parsing ("Too formal", "No emoji", "That's how I say it"). |
| **Jarvis Personal Context Explanation** | `PARTIAL` | Decision reasons array in SQLite. | **New:** Concise transparent explanation format: `Contact | Relationship | Topic | Tone | Action | Style | Humanness`. |

---

## 2. Target Architecture Pipeline

```
INCOMING MESSAGE (Text / Audio / Sticker)
   │
   ▼
[ 1. Contact & Relationship Identification ] (SQLite contacts, trust, pet names)
   │
   ▼
[ 2. Context & Topic Memory Retrieval ] (Open loops, shared history, taste graph)
   │
   ▼
[ 3. Conversation State & Momentum Tracker ] (STARTING, ACTIVE, CALM, ENDING, DORMANT)
   │
   ▼
[ 4. Conversational Opportunity Engine ]
   ├── Evaluate: Does this require response? Is silence more natural?
   └── Decision: SILENCE | REACT | REPLY | ASK | FOLLOW_UP | INTRODUCE_TOPIC | WAIT
   │
   ├── [ If SILENCE / WAIT ] ──► Store state, update loop, log observation, STOP.
   │
   └── [ If ACTIVE ACTION ]
          │
          ▼
       [ 5. Probabilistic Response Predictor ]
          ├── Length (single word, short phrase, sentence, burst)
          ├── Tone, Humor, Emoji, Code-Switching
          └── Follow-up / Topic Continuation anchor
          │
          ▼
       [ 6. Natural Response Generation ] (Persona & learned exemplars)
          │
          ▼
       [ 7. Anti-AI Voice Layer & Humanness Scoring ]
          ├── Check for generic AI filler ("Certainly", over-polite, explanations)
          ├── Score Humanness (0-100)
          └── If score < 70 ──► Rewritten / regenerated in authentic Morice voice
          │
          ▼
       [ 8. Message Fragmentation & Formatting ] (Natural lowercase, slang, bursts)
          │
          ▼
       [ 9. Risk & Autonomy Engine ] (Fails closed on critical/sensitive topics)
          │
          ▼
       [ 10. Action Gateway & Sender Bridge ] ──► WhatsApp Delivery
          │
          ▼
       [ 11. Learning Event & Open Loop Update ]
```

---

## 3. High-Value Implementation Plan

1. **Phase 1: Conversation State, Momentum & Opportunity Engine**
   - Tables: `conversation_states`, `open_conversation_loops`.
   - Action taxonomy: `SILENCE`, `REACT`, `REPLY`, `ASK`, `FOLLOW_UP`, `INTRODUCE_TOPIC`, `WAIT`.
   - Autonomous silence evaluation: Recognizes when "ok", "👍", or closed conversations should not be awkwardly replied to.

2. **Phase 2: Anti-AI Voice Layer & Humanness Scoring Engine**
   - Linguistic heuristics & pattern detectors for corporate/assistant phrasing.
   - Multidimensional humanness score with transparent penalties.
   - Automatic re-drafting loop when AI patterns are detected.

3. **Phase 3: Topic Memory Graph & Personal Taste Model**
   - Tables: `personal_tastes`, `topic_memories`.
   - Evidence-weighted affinity scoring (repeated discussions increase weight; explicit dislikes register negative).
   - Natural topic revival without awkward robotic timestamp citations.

4. **Phase 4: Message Fragmentation & Conversational Dynamics**
   - Integrated into `src/whatsapp/observer.py` and `src/agents/communication.py`.
   - Supports natural bursts of short WhatsApp texts.

5. **Phase 5: Shadow Mode & Multi-Turn Verification Benchmark**
   - Shadow mode logging to compare ARIA candidate predictions vs Morice's actual manual replies.
   - Multi-turn simulated dialogue test covering teasing, serious topics, food banter, and natural closure.
