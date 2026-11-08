package com.acme.shop;

import java.math.BigDecimal;

import jakarta.persistence.Entity;
import jakarta.persistence.ManyToOne;
import jakarta.persistence.Table;

@Entity
@Table(name = "orders")
public class Order {

	@ManyToOne
	private Customer customer;

	private BigDecimal total;

	public BigDecimal getTotal() {
		return total;
	}

}
