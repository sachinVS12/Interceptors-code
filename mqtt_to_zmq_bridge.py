import sys
import time
import json
import struct
import numpy as np
import paho.mqtt.client as mqtt
import zmq
from threading import Thread

# ---------------- CONFIG ----------------
BROKER = "192.168.1.231"
MQTT_TOPIC = "sarayu/d1/topic25"
ZMQ_PORT = 5555

HEADER_LEN = 100
TOTAL_LEN = 49252
SAMPLES = 4096

print("Starting MQTT → ZeroMQ JSON Bridge...")

# ZeroMQ Setup (PUB)
context = zmq.Context()
socket = context.socket(zmq.PUB)
socket.bind(f"tcp://*:{ZMQ_PORT}")
print(f"ZeroMQ PUB bound on tcp://*:{ZMQ_PORT} (JSON mode)")

# Global variables for data storage
latest_data = None
data_mutex = None

def on_connect(client, userdata, flags, rc):
    print(f"MQTT Connected with result code {rc}")
    client.subscribe(MQTT_TOPIC)
    print(f"Subscribed to MQTT topic: {MQTT_TOPIC}")

def on_message(client, userdata, msg):
    global latest_data
    try:
        if len(msg.payload) != TOTAL_LEN * 2:
            print(f"Invalid payload length: {len(msg.payload)} bytes")
            return

        # Parse binary payload
        raw = struct.unpack(f"<{TOTAL_LEN}H", msg.payload)
        payload = np.array(raw, dtype=np.uint16)

        idx = HEADER_LEN
        six_ch = payload[idx:idx + 6 * SAMPLES].reshape(SAMPLES, 6).astype(np.float32)
        idx += 6 * SAMPLES
        four_ch = payload[idx:idx + 4 * SAMPLES].reshape(SAMPLES, 4).astype(np.float32)
        idx += 4 * SAMPLES
        tacho_freq = payload[idx:idx + SAMPLES].astype(np.float32).tolist()
        idx += SAMPLES
        tacho_trig = payload[idx:idx + SAMPLES].astype(np.float32).tolist()

        analog = np.zeros((SAMPLES, 10), dtype=np.float32)
        analog[:, :6] = six_ch
        analog[:, 6:] = four_ch

        # Scale analog to mil units (-0.5 to 0.5)
        analog_scaled = ((analog - 32768) / 32768 * 0.5).tolist()

        # Store latest data (don't send immediately)
        latest_data = {
            "timestamp": time.time(),
            "analog": analog_scaled,          # 4096 x 10 list of lists
            "tacho_freq": tacho_freq,         # 4096 values
            "tacho_trigger": tacho_trig       # 4096 values
        }

    except Exception as e:
        print(f"Error in bridge: {e}")

def send_data_periodically():
    """Send data to ZeroMQ every 1 second"""
    global latest_data
    while True:
        time.sleep(1)  # Wait 1 second
        if latest_data is not None:
            try:
                socket.send_json(latest_data)
                if int(time.time()) % 5 == 0:   # Print status every 5 seconds
                    print(f"✓ Forwarded JSON to ZeroMQ every 1 sec | Analog shape: {len(latest_data['analog'])}x{len(latest_data['analog'][0])}")
            except Exception as e:
                print(f"Error sending data: {e}")

# MQTT Client
client = mqtt.Client()
client.on_connect = on_connect
client.on_message = on_message

try:
    client.connect(BROKER)
    client.loop_start()
    print("Bridge running... (MQTT binary → ZeroMQ JSON)  Press Ctrl+C to stop.")

    # Start the periodic sender thread
    sender_thread = Thread(target=send_data_periodically, daemon=True)
    sender_thread.start()
    print("Started 1-second periodic data sender thread")

    while True:
        time.sleep(1)

except KeyboardInterrupt:
    print("\nShutting down bridge...")
except Exception as e:
    print(f"Bridge error: {e}")
finally:
    client.loop_stop()
    client.disconnect()
    socket.close()
    context.term()
    print("Bridge stopped.")