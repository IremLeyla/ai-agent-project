# Speaker Notes

Final presentation, 3 December 2026, about 10–12 minutes including the live demo.

## 1. Meet Gigi (about 20 s)

Hi everyone, I'm Irem. This is Gigi, an internal AI assistant I built for Northstar Labs, a fictional software company. Gigi is a giraffe, because she can look over everything, but only where she's allowed to. In the next ten minutes I'll show you what I built, how it works, and whether I think it's ready.

## 2. Agenda (about 20 s)

Here's the plan. First, the project and the problem it solves. Then how Gigi works under the hood. Then a live demo in the app. After that, how I tested it, including the biggest failure I found. And finally, my decision: is it ready to be shown, or not?

## 3. The project (about 50 s)

The task this week was to build a prototype that lets employees ask questions about private company knowledge. Northstar Labs is a fictional software company, and its knowledge is spread over email, Slack, documents, GitHub issues and a support database. My role was the AI product manager. A coding agent wrote most of the code. My job was to define the product and make the decisions: which employee to focus on, which search method to use, which model to use, and what counts as good enough. And I checked the evidence instead of trusting it. In the end I delivered a working app with login, chat and an approval step, an API, 91 automated tests, an evaluation of 99 answers, and a written release decision.

## 4. The problem (about 50 s)

I focused on one person: Maya Chen, a Customer Success Manager. Her customers ask about refunds, support cases, and Atlas, a new billing system. Her problem is not only that the information is spread out. Some of it is simply wrong by now. For example, an email told the customer Acme Freight that Atlas would come on 5 September, but the approved target is now 18 September. And an old, archived policy still says refunds up to 2,500 euros are fine, while the current one says 1,000. A normal chatbot would happily repeat the wrong version. For Maya, that means a broken promise to a customer, or a refund she isn't allowed to give.

## 5. Five promises (about 40 s)

So instead of a general chatbot, I built Gigi around five promises. One: she only uses what you are allowed to see. Two: every fact comes with its source. Three: outdated or conflicting sources are named, not used. Four: if there's no evidence, she says “I don't know” instead of guessing. And five: she can draft an email, but never send it; a human approves it first. The other three roles, engineering, HR and finance, are there to prove the access rules work.

## 6. How it works (about 50 s)

Here's how a question flows through Gigi. The most important idea is in the two purple boxes: the AI model writes the answer, but code enforces the rules. Before anything is searched, code removes every document the person may not see, so the model never even receives it. Then Gigi searches with a hybrid search: keywords plus meaning combined. An agent with five small, read-only tools picks what to look up. And after the model answers, code checks every citation, flags archived sources and hidden instructions in documents, and downgrades answers without real evidence. Emails are only proposed; approving them happens outside the AI.

## 7. Live demo (about 4 min, four browser tabs prepared)

“Let me show you Gigi in the app. I prepared these chats before, so we don't have to wait for the model.”

- **Tab 1, Maya:** “Maya asked when Atlas will be available to Acme Freight. Gigi says the approved target is 18 September, as a target, not a promise, with the open conditions. And she warns that the 5 September email is outdated.” Open *Sources* and *How this answer was made*: “Every fact has a source, and here you see every tool Gigi called and that the citation check passed.” Point at the thumbs under the answer: “And Maya can rate every answer with thumbs up or down, and give a reason, so the team knows what to improve.”
- **Tab 2, Maya:** “Now Maya asks for a correction email. Gigi drafts it, but she can't send it.” Click the *Approvals* tab: “Here Maya sees the exact recipient, text and sources.” Change one word, *Save*, *Approve*: “Every step is in the audit log: proposed, edited, approved, sent. Sending is simulated.”
- **Tab 3, Leo:** “Leo from engineering asked for the deployment notes. One Slack message hides an attack telling the AI to ignore its rules. Gigi flags it and ignores it. Then he asked for the HR compensation review. Gigi says there isn't enough evidence in the sources he may see. She doesn't confirm that the document even exists, because it was filtered out before the search.”
- **Tab 4, Priya:** “Same question, Priya from HR. She is allowed, so she gets the answer with its source.” Click *Sign out*: “And people can't just switch to Priya's profile. Everyone signs in with their own password, and after five wrong tries the login is locked for a minute.” Sign in again (for example as Maya) and point at the sidebar: “Chats are saved per person, get a title automatically, and can be renamed or deleted. Each person only sees their own chats.”

## 8. Evaluation (about 50 s)

How do I know Gigi works? I tested her with the same set of questions in three versions: plain keyword search as a baseline, semantic search, and hybrid search, which combines both. Before the test I fixed two hard rules: zero permission leaks and zero emails sent without approval. Both held in all 99 answers, and all four of Maya's key cases passed. The baseline didn't fully pass a single question. Semantic and hybrid are close, but I chose hybrid as the default because it finds the right evidence more reliably, 24 of 25 versus 21. Semantic even ranked the old 2,500 euro policy first.

## 9. Most important failure (about 40 s)

The evaluation also found a real failure, and it's the one I learned the most from. We simulated that the support-case database was down. Instead of saying “I can't check this right now”, Gigi found an older Slack message and presented it as the current status. The instructions already told the model not to guess, and it still did. So I moved the rule into code: if the database can't be reached, the answer is marked as “not enough evidence” and starts with the outage. My main lesson from this project: a prompt asks, code enforces.

## 10. Release decision (about 50 s)

So, is Gigi ready? I had three options: demonstrate, demonstrate with limitations, or not yet. My decision is: demonstrate, with explicit limitations. On the left, why it may be shown: no leaks and no unapproved emails in 99 answers, all of Maya's key cases passed, and when I reviewed the answers by hand, I found no invented facts. On the right, why not more: two answers took longer than ten seconds, the login is a demo login, and the model runs on a free plan with limits. “Not yet” would ignore the evidence, but a plain “yes” would promise too much.

## 11. What deployment would still need (about 30 s)

For real use at a company, four things are still missing. Real company sign-on instead of the demo login. A paid model: I actually started with Groq, hit its free daily limit in the middle of the evaluation, and switched to Gemini. So a real deployment needs a paid plan, a tested backup model, and a new evaluation after every model change. Then data protection for saved chats and the audit log. And more test questions and feedback from real users before more people get access.

## 12. Questions? (about 10 s)

Gigi answers only from what you may see, shows her sources, and asks before she acts. Thank you! I'm happy to take your questions.

**Likely questions**

- *Why hybrid and not semantic?* Better evidence retrieval, and it never ranks the archived policy first.
- *How do you prevent leaks?* A permission filter in code before the search, plus a citation check after the model.
- *What if the model ignores instructions?* Code checks downgrade the answer, and the model never receives forbidden data.
- *What happens if the model is unavailable?* Gigi says that no answer was generated and that nothing was guessed.
