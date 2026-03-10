import numpy as np
import faiss
import pickle

print("Loading embeddings...")
embeddings = np.load("data/embeddings.npy").astype('float32')

print(f"Building FAISS index for {len(embeddings)} entries...")

# Normalize embeddings for cosine similarity
faiss.normalize_L2(embeddings)

# Build the index
dimension = embeddings.shape[1]
index = faiss.IndexFlatIP(dimension)
index.add(embeddings)

# Save the index
faiss.write_index(index, "data/faiss_index.bin")

print(f"✅ FAISS index built and saved!")
print(f"✅ Total entries indexed: {index.ntotal}")