# 1. Create virtual environment (recommended)

python -m venv venv
venv\Scripts\activate # Windows

# source venv/bin/activate # Linux/Mac

# 2. Install dependencies

pip install -r requirements.txt

# 3. Run bridge

python mqtt_to_zmq_bridge.py

# 4. In another terminal, run scope

python zmq_json_graph.py
