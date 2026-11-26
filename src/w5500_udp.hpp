#pragma once
#include <cstdint>
#include <cstddef>

class W5500Udp {
public:
	bool init();
	// Liest das nächste UDP-Datagramm in buffer (gibt Nutzdatenlänge zurück, 0 wenn leer)
	size_t receivePacket(uint8_t* buffer, size_t max_len);

private:
	void csSelect();
	void csDeselect();
	void writeReg(uint16_t addr, uint8_t block, uint8_t data);
	uint8_t readReg(uint16_t addr, uint8_t block);
	void writeBuf(uint16_t addr, uint8_t block, const uint8_t* buf, uint16_t len);
	void readBuf(uint16_t addr, uint8_t block, uint8_t* buf, uint16_t len);
};