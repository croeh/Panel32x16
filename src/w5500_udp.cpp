#include "w5500_udp.hpp"
#include "config.hpp"
#include "pico/stdlib.h"
#include "hardware/spi.h"
#include "pico/unique_id.h"
#include <cstdio>
#include <cstring>
#include <initializer_list>

// W5500 Block-Selektoren
static constexpr uint8_t BSB_COMMON	  = 0x00;
static constexpr uint8_t BSB_S0_REG	  = 0x01;
static constexpr uint8_t BSB_S0_RXBUF = 0x03;

// Common Register
static constexpr uint16_t REG_MR	  = 0x0000;
static constexpr uint16_t REG_GAR	  = 0x0001;
static constexpr uint16_t REG_SUBR	  = 0x0005;
static constexpr uint16_t REG_SHAR	  = 0x0009;
static constexpr uint16_t REG_SIPR	  = 0x000F;
static constexpr uint16_t REG_VERSION = 0x0039;

// Socket 0 Register
static constexpr uint16_t Sn_MR		  = 0x0000;
static constexpr uint16_t Sn_CR		  = 0x0001;
static constexpr uint16_t Sn_SR		  = 0x0003;
static constexpr uint16_t Sn_PORT	  = 0x0004;
static constexpr uint16_t Sn_RX_RSR	  = 0x0026;
static constexpr uint16_t Sn_RX_RD	  = 0x0028;

// Socket Befehle & Status
static constexpr uint8_t MR_UDP		  = 0x02;
static constexpr uint8_t CR_OPEN	  = 0x01;
static constexpr uint8_t CR_RECV	  = 0x40;
static constexpr uint8_t SOCK_UDP	  = 0x22;

void W5500Udp::csSelect()	{ gpio_put(Config::W5500_PIN_CS, 0); }
void W5500Udp::csDeselect() { gpio_put(Config::W5500_PIN_CS, 1); }

void W5500Udp::writeReg(uint16_t addr, uint8_t block, uint8_t data) {
	uint8_t header[3] = {
		static_cast<uint8_t>(addr >> 8),
		static_cast<uint8_t>(addr & 0xFF),
		static_cast<uint8_t>((block << 3) | 0x04) // Write Mode
	};
	csSelect();
	spi_write_blocking(spi0, header, 3);
	spi_write_blocking(spi0, &data, 1);
	csDeselect();
}

uint8_t W5500Udp::readReg(uint16_t addr, uint8_t block) {
	uint8_t header[3] = {
		static_cast<uint8_t>(addr >> 8),
		static_cast<uint8_t>(addr & 0xFF),
		static_cast<uint8_t>(block << 3) // Read Mode
	};
	uint8_t val = 0;
	csSelect();
	spi_write_blocking(spi0, header, 3);
	spi_read_blocking(spi0, 0x00, &val, 1);
	csDeselect();
	return val;
}

void W5500Udp::writeBuf(uint16_t addr, uint8_t block, const uint8_t* buf, uint16_t len) {
	uint8_t header[3] = {
		static_cast<uint8_t>(addr >> 8),
		static_cast<uint8_t>(addr & 0xFF),
		static_cast<uint8_t>((block << 3) | 0x04)
	};
	csSelect();
	spi_write_blocking(spi0, header, 3);
	spi_write_blocking(spi0, buf, len);
	csDeselect();
}

void W5500Udp::readBuf(uint16_t addr, uint8_t block, uint8_t* buf, uint16_t len) {
	uint8_t header[3] = {
		static_cast<uint8_t>(addr >> 8),
		static_cast<uint8_t>(addr & 0xFF),
		static_cast<uint8_t>(block << 3)
	};
	csSelect();
	spi_write_blocking(spi0, header, 3);
	spi_read_blocking(spi0, 0x00, buf, len);
	csDeselect();
}

bool W5500Udp::init() {
	// SPI0 mit 20 MHz initialisieren
	spi_init(spi0, 20 * 1000 * 1000);
	gpio_set_function(Config::W5500_PIN_MISO, GPIO_FUNC_SPI);
	gpio_set_function(Config::W5500_PIN_SCK,  GPIO_FUNC_SPI);
	gpio_set_function(Config::W5500_PIN_MOSI, GPIO_FUNC_SPI);

	// CS Pin
	gpio_init(Config::W5500_PIN_CS);
	gpio_set_dir(Config::W5500_PIN_CS, GPIO_OUT);
	csDeselect();

	// Hardware Reset des W5500
	gpio_init(Config::W5500_PIN_RST);
	gpio_set_dir(Config::W5500_PIN_RST, GPIO_OUT);
	gpio_put(Config::W5500_PIN_RST, 0);
	sleep_ms(10);
	gpio_put(Config::W5500_PIN_RST, 1);
	sleep_ms(50);

	// Chip-Version prüfen (muss 0x04 sein)
	if (readReg(REG_VERSION, BSB_COMMON) != 0x04) {
		return false;
	}

	// Software Reset
	writeReg(REG_MR, BSB_COMMON, 0x80);
	sleep_ms(10);

	// Netzwerkkonfiguration schreiben
	writeBuf(REG_GAR,  BSB_COMMON, Config::GATEWAY_IP,	4);
	writeBuf(REG_SUBR, BSB_COMMON, Config::SUBNET_MASK, 4);
	uint8_t mac[6], ip[4];
	std::memcpy(mac, Config::MAC_ADDR, sizeof(mac));
	std::memcpy(ip, Config::LOCAL_IP, sizeof(ip));
	pico_unique_board_id_t id;
	pico_get_unique_board_id(&id);
	std::memcpy(mac + 3, id.id + PICO_UNIQUE_BOARD_ID_SIZE_BYTES - 3, 3);
	for (uint pin : {Config::ID_PIN_1, Config::ID_PIN_2}) {
		gpio_init(pin);
		gpio_pull_up(pin);
	}
	sleep_ms(1);
	ip[3] = static_cast<uint8_t>(ip[3] + (gpio_get(Config::ID_PIN_1) ? 0 : 1) + (gpio_get(Config::ID_PIN_2) ? 0 : 2));
	writeBuf(REG_SHAR, BSB_COMMON, mac, 6);
	writeBuf(REG_SIPR, BSB_COMMON, ip,  4);
	printf("IP %u.%u.%u.%u, MAC %02X:%02X:%02X:%02X:%02X:%02X\n",
	       ip[0], ip[1], ip[2], ip[3], mac[0], mac[1], mac[2], mac[3], mac[4], mac[5]);

	// Socket 0 als UDP öffnen
	writeReg(Sn_MR, BSB_S0_REG, MR_UDP);
	writeReg(Sn_PORT,	  BSB_S0_REG, static_cast<uint8_t>(Config::UDP_LISTEN_PORT >> 8));
	writeReg(Sn_PORT + 1, BSB_S0_REG, static_cast<uint8_t>(Config::UDP_LISTEN_PORT & 0xFF));
	writeReg(Sn_CR, BSB_S0_REG, CR_OPEN);
	sleep_ms(5);

	return (readReg(Sn_SR, BSB_S0_REG) == SOCK_UDP);
}

size_t W5500Udp::receivePacket(uint8_t* buffer, size_t max_len) {
	uint16_t rx_size = (static_cast<uint16_t>(readReg(Sn_RX_RSR, BSB_S0_REG)) << 8) |
						readReg(Sn_RX_RSR + 1, BSB_S0_REG);
	if (rx_size < 8) {
		return 0; // W5500 UDP-Header ist 8 Byte (4B Src-IP, 2B Src-Port, 2B Payload-Len)
	}

	uint16_t rd_ptr = (static_cast<uint16_t>(readReg(Sn_RX_RD, BSB_S0_REG)) << 8) |
					   readReg(Sn_RX_RD + 1, BSB_S0_REG);

	uint8_t udp_hdr[8];
	readBuf(rd_ptr, BSB_S0_RXBUF, udp_hdr, 8);
	rd_ptr += 8;

	uint16_t payload_len = (static_cast<uint16_t>(udp_hdr[6]) << 8) | udp_hdr[7];
	size_t copy_len = (payload_len < max_len) ? payload_len : max_len;

	if (copy_len > 0) {
		readBuf(rd_ptr, BSB_S0_RXBUF, buffer, static_cast<uint16_t>(copy_len));
	}
	rd_ptr += payload_len;

	// Lesezeiger im W5500 aktualisieren und Empfang bestätigen
	writeReg(Sn_RX_RD,	   BSB_S0_REG, static_cast<uint8_t>(rd_ptr >> 8));
	writeReg(Sn_RX_RD + 1, BSB_S0_REG, static_cast<uint8_t>(rd_ptr & 0xFF));
	writeReg(Sn_CR,		   BSB_S0_REG, CR_RECV);

	return copy_len;
}