.PHONY: run test install clean

# Run the agent interactively
run:
	python main.py

# Run with a custom instruction
run-custom:
	python main.py --instruction "Categorize everything and flag anything unusual this month."

# Non-interactive run (no human checkpoint prompt)
run-auto:
	python main.py --non-interactive

# Run evaluation harness
test:
	python tests/test_eval.py

# Run evaluation harness via pytest (verbose, with monkeypatch tests)
test-full:
	pytest tests/test_eval.py -v

# Install dependencies
install:
	pip install -r requirements.txt

# Clean pyc files
clean:
	find . -type f -name "*.pyc" -delete
	find . -type d -name "__pycache__" -exec rm -rf {} + 2>/dev/null || true
