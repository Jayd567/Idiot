import redis
import time

# Connect to the default WSL Redis port
r = redis.Redis(host='127.0.0.1', port=6379, decode_responses=True)

# 🛑 SET YOUR PERSONAL DISCORD USER ID HERE
# (Right-click your name in Discord -> Copy User ID)
USER_ID = "YOUR_PERSONAL_DISCORD_ID" 

print(f"Starting database reconstruction for developer account: {USER_ID}")

# 1. Inject your exact target economy balances
# (Change '1500000' to whatever your wallet balance was)
r.set(f"economy:wallet:{USER_ID}", "1500000")

# 2. Rebuild your hand-crafted inventory item tracking
# This populates your inventory mapping directly with the required keys
inventory_items = {
    "offshore_account": "1",
    "idiot_crown": "1",
    "idiot_idol": "1",
    "hunting_rifle": "1",
    "shovel": "1",
    "farming_hoe": "1"
}
r.hset(f"economy:inventory:{USER_ID}", mapping=inventory_items)

# 3. Re-initialize a perfect-stat, chipped security pet
r.set(f"pets:user_pet:{USER_ID}", "dragon")

now_epoch = int(time.time())
pet_data = {
    "last_fed": str(now_epoch),
    "last_washed": str(now_epoch),
    "last_played": str(now_epoch),
    "microchipped": "1"
}
r.hset(f"pets:stats:{USER_ID}", mapping=pet_data)

print("✅ Account profile keys successfully rebuilt in active Redis memory.")
