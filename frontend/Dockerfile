# Build node app
FROM node:18

WORKDIR /app

# Copy package files
COPY package*.json ./

# Install dependencies
RUN npm install

# Copy code
COPY . .

# Expose React port
EXPOSE 3000

# Start app
CMD ["npm", "start"]
